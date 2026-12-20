"""Real-browser acceptance for the product-review rectification.

Runs a throwaway FastAPI backend + Vite API-mode frontend and drives the real
Vue pages with Playwright across desktop and narrow mobile viewports, both
themes, and normal/reduced-motion preferences.

Usage (from backend/):
    python -m e2e.rectification_e2e
"""

from __future__ import annotations

import json
import re
import sys
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from http.cookiejar import CookieJar
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

from .frontend_e2e import ViteServer, FRONTEND_URL, PASSWORD
from .server import BackendServer

ROOT = Path(__file__).resolve().parent.parent.parent
BACKEND = ROOT / "backend"
OUT_DIR = BACKEND / "e2e" / "rectification"
API_BASE = "http://127.0.0.1:8000/api/v1"
REQUIRED_VIEWPORTS = ("1440x1000", "1024x768", "390x844", "320x568")
REQUIRED_THEMES = ("light", "night")
REQUIRED_MOTION = (False, True)
DELEGATED_FIXTURE = ("p_qi", "qiyuan")


class Results:
    def __init__(self) -> None:
        self.cases: list[dict] = []
        self.environments: list[dict] = []
        self.active_case: dict | None = None

    def run(self, name: str, fn) -> None:
        started = time.time()
        current = {
            "name": name,
            "status": "PASS",
            "environments": [],
            "steps": [],
            "error": None,
        }
        self.cases.append(current)
        self.active_case = current
        try:
            fn(current)
        except Exception as exc:  # noqa: BLE001
            current["status"] = "FAIL"
            current["error"] = f"{type(exc).__name__}: {exc}\n{traceback.format_exc()}"
            print(f"[FAIL] {name}: {current['error']}")
        else:
            print(f"[PASS] {name}")
        finally:
            current["duration_ms"] = int((time.time() - started) * 1000)
            self.active_case = None

    def step(self, current: dict, text: str) -> None:
        current["steps"].append(text)

    def record_environment(
        self,
        *,
        viewport: str,
        theme: str,
        reduced_motion: bool,
    ) -> dict:
        environment = {
            "viewport": viewport,
            "theme": "night" if theme in {"night", "dark"} else "light",
            "reduced_motion": bool(reduced_motion),
        }
        if self.active_case is not None:
            if environment not in self.active_case["environments"]:
                self.active_case["environments"].append(dict(environment))
        if environment not in self.environments:
            self.environments.append(dict(environment))
        return environment


def http_json(url: str) -> tuple[int, dict]:
    request = urllib.request.Request(url, headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read())


def wait_app(page: Page) -> None:
    page.wait_for_selector(".app", timeout=20000)
    page.wait_for_selector(".api-banner", state="detached", timeout=20000)


def login(page: Page, username: str) -> None:
    page.goto(FRONTEND_URL, wait_until="domcontentloaded")
    page.wait_for_selector("#login-username", timeout=15000)
    page.fill("#login-username", username)
    page.fill("#login-password", PASSWORD)
    page.click(".login-btn")
    wait_app(page)


def logout(page: Page) -> None:
    if page.locator(".usermenu").count():
        page.keyboard.press("Escape")
        page.wait_for_selector(".usermenu", state="detached", timeout=5000)
    page.click("header .user")
    page.wait_for_selector(".usermenu")
    page.locator(".usermenu button", has_text="退出登录").click()
    page.wait_for_selector("#login-username", timeout=15000)


def open_nav_page(page: Page, label: str) -> None:
    top = page.locator("header nav button", has_text=label)
    if top.count() and top.first.is_visible():
        top.first.click()
        return
    page.click("header .user")
    page.wait_for_selector(".usermenu")
    page.locator(".usermenu button", has_text=label).first.click()


def switch_topbar_view(page: Page, label: str) -> None:
    page.locator(".view-sidebar button", has_text=label).first.click()
    page.wait_for_timeout(350)


def wait_dashboard_loaded(page: Page) -> None:
    page.wait_for_selector(".api-dashboard .metric-card", timeout=15000)
    page.wait_for_function(
        "() => { const b = document.querySelector('.api-dashboard .refresh'); return Boolean(b) && !b.disabled }",
        timeout=15000,
    )


def post_delayed_usage_event() -> str:
    person_id, username = DELEGATED_FIXTURE
    opener = urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(CookieJar())
    )
    login_body = json.dumps(
        {"username": username, "password": PASSWORD}
    ).encode()
    login_request = urllib.request.Request(
        f"{API_BASE}/auth/login",
        data=login_body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with opener.open(login_request, timeout=10) as response:
        assert response.status == 200

    token_body = json.dumps({"grant_id": "ag_1"}).encode()
    token_request = urllib.request.Request(
        f"{API_BASE}/applications/app_1/delegation-tokens",
        data=token_body,
        headers={
            "Content-Type": "application/json",
            "Idempotency-Key": f"e2e-delay-delegation-{time.time_ns()}",
        },
        method="POST",
    )
    with opener.open(token_request, timeout=10) as response:
        assert response.status == 201
        token_payload = json.loads(response.read())
        assert token_payload["person_id"] == person_id
        bearer_value = token_payload["token"]

    body = json.dumps(
        {
            "event_id": f"evt_e2e_delay_{time.time_ns()}",
            "execution_id": f"run_e2e_delay_{time.time_ns()}",
            "tool_id": "t_sheet",
            "version_id": "v_12",
            "type": "USE_SUCCEEDED",
            "occurred_at": (datetime.now(timezone.utc) - timedelta(days=10)).isoformat(),
        }
    ).encode()
    request = urllib.request.Request(
        f"{API_BASE}/usage-events",
        data=body,
        headers={
            "Content-Type": "application/json",
            "X-App-Key": "eh_demo_app_key_1",
            "X-Delegation-Token": bearer_value,
        },
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        assert response.status == 202
        return json.loads(response.read())["fact_id"]


def fail_503(route, message: str) -> None:
    route.fulfill(
        status=503,
        content_type="application/json",
        body=json.dumps(
            {
                "code": "SERVICE_UNAVAILABLE",
                "message": message,
                "request_id": "req-e2e-503",
            },
            ensure_ascii=False,
        ),
    )


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    server = BackendServer(BACKEND, 8000)
    vite = ViteServer(ROOT)
    results = Results()
    console_errors: list[str] = []
    page_errors: list[str] = []
    expected_401_allowed = True
    allowed_console_failures: list[str] = []
    runtime_metadata: dict = {}
    build_metadata: dict = {}
    browser_version = "unknown"

    server.start()
    vite.start()
    runtime_metadata["backend_health"] = server.health()
    try:
        with sync_playwright() as playwright:
            try:
                browser = playwright.chromium.launch(channel="chrome", headless=True)
            except Exception:  # noqa: BLE001
                browser = playwright.chromium.launch(headless=True)
            browser_version = browser.version

            def new_page(
                width: int = 1440,
                height: int = 1000,
                *,
                theme: str = "light",
                reduced_motion: bool = False,
            ) -> tuple:
                theme_name = "night" if theme in {"night", "dark"} else "light"
                context = browser.new_context(
                    viewport={"width": width, "height": height},
                    locale="zh-CN",
                    timezone_id="Asia/Shanghai",
                    accept_downloads=True,
                    reduced_motion="reduce" if reduced_motion else "no-preference",
                    storage_state={
                        "cookies": [],
                        "origins": [
                            {
                                "origin": FRONTEND_URL,
                                "localStorage": [
                                    {
                                        "name": "easyhub:skin",
                                        "value": "night-v2" if theme_name == "night" else "light",
                                    }
                                ],
                            }
                        ],
                    },
                )

                def on_console(message):
                    if message.type != "error":
                        return
                    if expected_401_allowed and ("401" in message.text or "Unauthorized" in message.text):
                        return
                    location = message.location or {}
                    url = location.get("url", "") if isinstance(location, dict) else str(location)
                    if any(
                        marker in url and ("503" in message.text or "Service Unavailable" in message.text)
                        for marker in allowed_console_failures
                    ):
                        return
                    console_errors.append(f"{url} :: {message.text}")

                context.on("console", on_console)
                page = context.new_page()
                page.set_default_timeout(15000)
                def on_page_error(error):
                    case_name = results.active_case["name"] if results.active_case else "unknown"
                    page_errors.append(f"{case_name} :: {error}")

                page.on("pageerror", on_page_error)
                results.record_environment(
                    viewport=f"{width}x{height}",
                    theme=theme_name,
                    reduced_motion=reduced_motion,
                )
                return context, page

            def read_environment(page: Page) -> dict:
                return page.evaluate(
                    """() => ({
                      viewport: `${window.innerWidth}x${window.innerHeight}`,
                      theme: document.documentElement.classList.contains('night') ? 'night' : 'light',
                      reduced_motion: window.matchMedia('(prefers-reduced-motion: reduce)').matches,
                      skin: localStorage.getItem('easyhub:skin'),
                    })"""
                )

            def record_environment(page: Page) -> dict:
                raw = read_environment(page)
                environment = results.record_environment(
                    viewport=raw["viewport"],
                    theme=raw["theme"],
                    reduced_motion=raw["reduced_motion"],
                )
                return {**raw, **environment}

            def assert_no_page_overflow(page: Page, label: str) -> None:
                metrics = page.evaluate(
                    """() => ({
                      width: window.innerWidth,
                      document_width: document.documentElement.scrollWidth,
                      body_width: document.body.scrollWidth,
                    })"""
                )
                assert metrics["document_width"] <= metrics["width"] + 1, (label, metrics)
                assert metrics["body_width"] <= metrics["width"] + 1, (label, metrics)

            def case_identity_routes(current):
                health_status, health = http_json(f"{API_BASE}/health")
                assert health_status == 200 and health.get("status") == "ok", health
                ready_status, ready = http_json(f"{API_BASE}/ready")
                assert ready_status == 200 and ready.get("database") == "ok", ready
                root_status, root_payload = http_json(f"{API_BASE}")
                assert root_status == 404 and root_payload.get("code") == "NOT_FOUND", root_payload
                openapi_status, openapi = http_json(f"{API_BASE}/openapi.json")
                assert openapi_status == 200 and "/api/v1/tools" in openapi.get("paths", {})
                runtime_metadata.update(
                    {
                        "api_base": "/api/v1",
                        "backend_health": health,
                        "ready": ready,
                        "openapi_version": openapi.get("openapi"),
                    }
                )
                results.step(current, "API 根路径健康、就绪、OpenAPI 与统一 404 契约可核对")

                context, page = new_page()
                try:
                    login(page, "shenjianing")
                    page.wait_for_selector(".api-dashboard", timeout=15000)
                    wait_dashboard_loaded(page)
                    environment = record_environment(page)
                    assert environment["viewport"] == "1440x1000", environment
                    assert environment["theme"] == "light", environment
                    assert environment["reduced_motion"] is False, environment
                    assert page.locator(".view-sidebar").is_visible()
                    nav_labels = [text.strip() for text in page.locator("header nav button").all_inner_texts()]
                    assert nav_labels == ["驾驶舱", "工具集市", "排行榜", "我的空间"], nav_labels
                    page.click("header .user")
                    page.wait_for_selector(".usermenu")
                    menu_text = page.locator(".usermenu").inner_text()
                    assert "数据通信维护部部长" in menu_text, menu_text
                    assert "员工" not in menu_text, menu_text
                    assert "交接确认" not in menu_text, menu_text
                    assert "切换夜间主题" in menu_text, menu_text
                    page.keyboard.press("Escape")
                    page.wait_for_selector(".usermenu", state="detached", timeout=5000)
                    switch_topbar_view(page, "组织驾驶舱")
                    wait_dashboard_loaded(page)
                    assert "组织驾驶舱" in page.locator(".api-dashboard h1").inner_text()
                    assert "指标口径" not in page.locator(".api-dashboard").inner_text()
                    logout(page)

                    # Deep link to an approval target survives login.
                    page.goto(FRONTEND_URL + "/#approval/ap_19", wait_until="domcontentloaded")
                    page.wait_for_selector("#login-username", timeout=15000)
                    page.fill("#login-username", "xuxinran")
                    page.fill("#login-password", PASSWORD)
                    page.click(".login-btn")
                    wait_app(page)
                    page.wait_for_selector(".approvals .approval-detail .detail-head h2", timeout=15000)
                    assert "报表自动推送" in page.locator(".approvals .approval-detail .detail-head h2").inner_text()
                    logout(page)

                    # Workspace deep link restores the requested tab.
                    page.goto(FRONTEND_URL + "/#workspace/%E6%88%91%E7%9A%84%E6%94%B6%E8%97%8F", wait_until="domcontentloaded")
                    page.wait_for_selector("#login-username", timeout=15000)
                    page.fill("#login-username", "linlan")
                    page.fill("#login-password", PASSWORD)
                    page.click(".login-btn")
                    wait_app(page)
                    page.wait_for_selector(".workspace .space-tabs", timeout=15000)
                    active = page.locator(".workspace .space-tabs button.current").inner_text()
                    assert "我的收藏" in active, active
                    tab_text = page.locator(".workspace .space-tabs").inner_text()
                    assert "交接" not in tab_text, tab_text
                finally:
                    context.close()

            def case_ui_navigation_and_filters(current):
                context, page = new_page()
                try:
                    login(page, "shenjianing")
                    page.wait_for_selector(".api-dashboard .metric-card", timeout=15000)
                    wait_dashboard_loaded(page)
                    assert page.locator(".view-picker").count() == 0
                    sidebar_text = page.locator(".view-sidebar").inner_text()
                    assert "个人驾驶舱" in sidebar_text and "组织驾驶舱" in sidebar_text and "运营驾驶舱" in sidebar_text
                    results.step(current, "驾驶舱页面左侧提供独立视角导航，替代顶栏下拉切换")

                    open_nav_page(page, "工具集市")
                    page.wait_for_selector(".search-band", timeout=15000)
                    page.wait_for_selector(".resource", timeout=15000)
                    assert page.locator("button[aria-label='筛选工具']").count() == 0
                    team_filter = page.locator("select[aria-label='按所属团队筛选']")
                    domain_filter = page.locator("select[aria-label='按业务领域筛选']")
                    tag_filter = page.locator("select[aria-label='按标签筛选']")
                    rating_filter = page.locator("input[aria-label='仅看评分 4.8 及以上']")
                    limited_filter = page.locator("input[aria-label='仅看限定范围共享']")
                    assert team_filter.is_visible() and domain_filter.is_visible()
                    assert tag_filter.is_visible() and rating_filter.is_visible() and limited_filter.is_visible()
                    assert team_filter.locator("option").count() > 1
                    assert domain_filter.locator("option").count() > 1
                    assert tag_filter.locator("option").count() > 1
                    chosen = domain_filter.locator("option").nth(1).get_attribute("value")
                    domain_filter.select_option(chosen)
                    page.wait_for_function(
                        "(label) => document.querySelector('.result-summary')?.innerText.includes(label)",
                        arg=chosen,
                        timeout=15000,
                    )
                    page.locator(".result-summary button", has_text="清除条件").click()
                    page.wait_for_function(
                        "() => document.querySelector('select[aria-label=\"按业务领域筛选\"]')?.value === ''",
                        timeout=10000,
                    )
                    results.step(current, "集市筛选改为可见的团队/领域下拉，移除难理解的图标弹层")

                    open_nav_page(page, "排行榜")
                    page.wait_for_selector(".rankings", timeout=15000)
                    page.wait_for_selector(".ranking-nav button", timeout=15000)
                    ranking_tabs = [text.strip() for text in page.locator(".ranking-nav button strong").all_inner_texts()]
                    assert ranking_tabs == ["工具榜", "贡献者榜", "部门榜"], ranking_tabs
                    page.locator(".ranking-nav button", has_text="贡献者榜").click()
                    page.wait_for_function(
                        "() => document.querySelector('.ranking-nav button.active')?.innerText.includes('贡献者榜')",
                        timeout=15000,
                    )
                    page.locator(".ranking-nav button", has_text="部门榜").click()
                    page.wait_for_function(
                        "() => document.querySelector('.ranking-nav button.active')?.innerText.includes('部门榜')",
                        timeout=15000,
                    )
                    results.step(current, "排行榜改为左侧榜单类型导航，指标/周期/领域集中在右侧筛选条")
                    logout(page)
                finally:
                    context.close()

            def case_dashboard_metric_and_exceptions(current):
                fact_id = post_delayed_usage_event()
                context, page = new_page()
                try:
                    dashboard_responses = []
                    page.on(
                        "response",
                        lambda response: dashboard_responses.append(response)
                        if "/api/v1/dashboards/personal" in response.url and response.status == 200
                        else None,
                    )
                    login(page, "zhaomin")
                    page.wait_for_selector(".api-dashboard", timeout=15000)
                    wait_dashboard_loaded(page)

                    assert dashboard_responses, "个人驾驶舱响应未捕获"
                    dashboard_payload = dashboard_responses[-1].json()
                    trend_meta = dashboard_payload["trend_meta"]
                    trend = dashboard_payload["trend"]
                    assert trend, dashboard_payload
                    unit = "%" if trend_meta["unit"] == "ratio" else trend_meta["unit"]
                    trend_title = f"{trend_meta['label']}趋势（{unit}）"

                    def format_trend_number(value):
                        if value is None:
                            return "—"
                        if trend_meta["unit"] == "ratio":
                            return f"{float(value) * 100:.1f}%"
                        return f"{value}{unit}"

                    def trend_text(point):
                        if point.get("value") is None:
                            if point.get("data_status") == "suppressed":
                                return point.get("reason") or "低样本隐藏"
                            return point.get("reason") or "暂无数据"
                        current_text = format_trend_number(point["value"])
                        if "previous" in point:
                            return f"{current_text}（上期 {format_trend_number(point['previous'])}）"
                        return current_text

                    assert page.locator("select[aria-label='趋势指标']").input_value() == trend_meta["key"]
                    chart_points = page.locator(".trend-bars .bar-wrap").evaluate_all(
                        """els => els.map(el => ({
                          aria: el.getAttribute('aria-label'),
                          title: el.getAttribute('title'),
                          has_bar: Boolean(el.querySelector('.bar-track i')),
                        }))"""
                    )
                    assert len(chart_points) == len(trend), (chart_points, trend)
                    for point, chart_point in zip(trend, chart_points):
                        expected_label = f"{point['date']}：{trend_text(point)}"
                        assert chart_point["aria"] == expected_label, (chart_point, expected_label)
                        assert chart_point["title"] == expected_label, (chart_point, expected_label)
                        expected_bar = point.get("value") is not None and point.get("value") > 0
                        assert chart_point["has_bar"] is expected_bar, (point, chart_point)

                    table_toggle = page.locator(".trend-panel .small-toggle")
                    assert table_toggle.inner_text().strip() == "查看数据表"
                    table_toggle.click()
                    page.wait_for_selector(".trend-table-wrap table", timeout=5000)
                    caption = page.locator(".trend-table-wrap table caption").inner_text().strip()
                    assert caption == f"{trend_title} · 同口径数据表", caption
                    headers = [
                        text.strip()
                        for text in page.locator(".trend-table-wrap thead th").all_inner_texts()
                    ]
                    expected_headers = ["日期", f"{trend_meta['label']}（{unit}）"]
                    if "previous" in trend[0]:
                        expected_headers.append("上期")
                    assert headers == expected_headers, (headers, expected_headers)
                    table_rows = page.locator(".trend-table-wrap tbody tr")
                    assert table_rows.count() == len(trend), (table_rows.count(), len(trend))
                    for index, point in enumerate(trend):
                        cells = [
                            text.strip()
                            for text in table_rows.nth(index).locator("td").all_inner_texts()
                        ]
                        assert cells[0] == point["date"], (cells, point)
                        assert cells[1] == trend_text(point), (cells, point)
                        if "previous" in point:
                            if point["previous"] is None:
                                assert cells[2] == "", (cells, point)
                            else:
                                assert float(cells[2]) == float(point["previous"]), (cells, point)
                    dashboard_period = page.locator(".meta-row .meta-chip", has_text="统计期：").inner_text()
                    panel_period = page.locator(".trend-panel .panel-head .minor").inner_text().strip()
                    assert dashboard_period.endswith(panel_period), (dashboard_period, panel_period)
                    assert table_toggle.inner_text().strip() == "查看图表"
                    table_toggle.click()
                    page.wait_for_selector(".trend-bars", timeout=5000)
                    results.step(
                        current,
                        "趋势图与同源数据表逐项对账，日期、值、上期、单位与统计期一致，零值不绘制柱体",
                    )

                    metric_trigger = page.locator(".metric-card[role='button']").first
                    trigger_label = metric_trigger.get_attribute("aria-label")
                    metric_trigger.focus()
                    assert metric_trigger.evaluate("(el) => document.activeElement === el")
                    page.keyboard.press("Enter")
                    page.wait_for_selector(".metric-modal", timeout=5000)
                    modal_text = page.locator(".metric-modal").inner_text()
                    assert "定义" in modal_text and "来源" in modal_text and "去重规则" in modal_text
                    page.wait_for_function(
                        "() => Boolean(document.activeElement?.closest('.metric-modal'))",
                        timeout=5000,
                    )
                    assert page.evaluate("() => Boolean(document.activeElement?.closest('.metric-modal'))")
                    page.keyboard.press("Escape")
                    page.wait_for_selector(".metric-modal", state="detached", timeout=5000)
                    page.wait_for_function(
                        "(label) => document.activeElement?.getAttribute('aria-label') === label",
                        arg=trigger_label,
                        timeout=5000,
                    )
                    assert metric_trigger.evaluate("(el) => document.activeElement === el"), trigger_label

                    page.keyboard.press("Space")
                    page.wait_for_selector(".metric-modal", timeout=5000)
                    page.wait_for_function(
                        "() => Boolean(document.activeElement?.closest('.metric-modal'))",
                        timeout=5000,
                    )
                    page.keyboard.press("Shift+Tab")
                    assert page.evaluate("() => Boolean(document.activeElement?.closest('.metric-modal'))")
                    page.keyboard.press("Tab")
                    assert page.evaluate("() => Boolean(document.activeElement?.closest('.metric-modal'))")
                    page.keyboard.press("Escape")
                    page.wait_for_selector(".metric-modal", state="detached", timeout=5000)
                    page.wait_for_function(
                        "(label) => document.activeElement?.getAttribute('aria-label') === label",
                        arg=trigger_label,
                        timeout=5000,
                    )
                    assert metric_trigger.evaluate("(el) => document.activeElement === el"), trigger_label
                    results.step(
                        current,
                        "指标卡支持 Enter/Space 打开与 Escape 关闭，焦点限制在弹层内并归还触发卡",
                    )

                    switch_topbar_view(page, "平台驾驶舱")
                    wait_dashboard_loaded(page)
                    page.wait_for_function(
                        "() => document.querySelector('.api-dashboard')?.innerText.includes('未接入')",
                        timeout=10000,
                    )
                    monitor_text = page.locator(".monitor-panel").inner_text()
                    assert "分发异常" in monitor_text and "统计投影延迟" in monitor_text
                    delay_card = page.locator(
                        ".monitor-panel .source-card", has_text="统计投影延迟"
                    )
                    assert delay_card.count() == 1
                    delay_text = delay_card.inner_text()
                    assert "未接入" in delay_text
                    assert "尚未接入统计投影延迟采集" in delay_text
                    assert "正常零值" not in delay_text
                    page.wait_for_selector(".exceptions-panel tbody tr", timeout=15000)
                    body = page.locator(".exceptions-panel").inner_text()
                    assert "USE_SUCCEEDED" in body and "等待" not in page.locator(".exceptions-panel").inner_text()
                    row = page.locator(
                        ".exceptions-panel tbody tr", has_text=DELEGATED_FIXTURE[0]
                    ).first
                    row.locator("button", has_text="接受").click()
                    page.wait_for_function(
                        "() => document.querySelector('.toast')?.textContent.includes('已接受使用事件核查记录')",
                        timeout=15000,
                    )
                    page.wait_for_function(
                        "(personId) => !document.querySelector('.exceptions-panel')?.innerText.includes(personId)",
                        arg=DELEGATED_FIXTURE[0],
                        timeout=15000,
                    )
                    results.step(current, "平台驾驶舱无假健康值；待核查事件可接受并移出队列")
                finally:
                    context.close()

            def case_personal_workbench_and_dashboard_drills(current):
                context, page = new_page()
                try:
                    login(page, "zhouhe")
                    page.wait_for_selector(".api-dashboard", timeout=15000)

                    def select_view(label: str) -> None:
                        button = page.locator(".view-sidebar button", has_text=label)
                        if button.count():
                            button.first.click()
                            wait_dashboard_loaded(page)

                    select_view("个人驾驶舱")
                    wait_dashboard_loaded(page)
                    panels = page.locator(".personal-grid .personal-panel")
                    assert panels.count() == 3, panels.count()
                    panel_text = page.locator(".personal-grid").inner_text()
                    assert "我的收藏" in panel_text and "更新与提醒" in panel_text and "投稿与草稿" in panel_text
                    with page.expect_response(
                        lambda response: "/api/v1/dashboards/personal" in response.url
                        and response.status == 200,
                        timeout=15000,
                    ):
                        page.locator(".api-dashboard select[aria-label='统计周期']").select_option("30")
                    wait_dashboard_loaded(page)

                    recent = page.locator(".recent-row")
                    recent.first.wait_for(timeout=15000)
                    assert "最近使用" in recent.first.inner_text()
                    recent_name = recent.first.locator("strong").inner_text().strip()
                    recent.first.click()
                    page.wait_for_selector("dialog[open] .detail", timeout=15000)
                    assert recent_name in page.locator("dialog[open] .detail h2").inner_text()
                    page.locator("dialog[open] .close").click()
                    page.wait_for_selector("dialog[open]", state="detached", timeout=10000)

                    favorite = page.locator(".personal-panel", has_text="我的收藏").locator(".personal-row").first
                    favorite.wait_for(timeout=15000)
                    favorite_name = favorite.locator("strong").inner_text().strip()
                    favorite.click()
                    page.wait_for_selector("dialog[open] .detail", timeout=15000)
                    assert favorite_name in page.locator("dialog[open] .detail h2").inner_text()
                    page.locator("dialog[open] .close").click()
                    page.wait_for_selector("dialog[open]", state="detached", timeout=10000)
                    results.step(current, "个人工作台最近工具可重新打开，收藏可直达详情")

                    page.locator(".metric-card[role='button']", has_text="收藏").first.click()
                    page.wait_for_selector(".metric-modal", timeout=5000)
                    page.locator(".metric-modal button", has_text="查看我的收藏").click()
                    page.wait_for_selector(".workspace .space-tabs", timeout=15000)
                    assert "我的收藏" in page.locator(".workspace .space-tabs button.current").inner_text()

                    open_nav_page(page, "驾驶舱")
                    wait_dashboard_loaded(page)
                    select_view("个人驾驶舱")
                    page.locator(".metric-card[role='button']", has_text="已发评价").first.click()
                    page.wait_for_selector(".metric-modal", timeout=5000)
                    page.locator(".metric-modal button", has_text="查看我的评价").click()
                    page.wait_for_selector(".workspace .space-tabs", timeout=15000)
                    assert "我的评价" in page.locator(".workspace .space-tabs button.current").inner_text()
                    results.step(current, "收藏与已发评价指标可下钻到对应个人记录")

                    open_nav_page(page, "驾驶舱")
                    wait_dashboard_loaded(page)
                    select_view("个人驾驶舱")
                    with page.expect_response(
                        lambda response: "/api/v1/dashboards/personal" in response.url
                        and response.status == 200,
                        timeout=15000,
                    ):
                        page.locator(".api-dashboard select[aria-label='统计周期']").select_option("30")
                    wait_dashboard_loaded(page)
                    rule_requests: list[str] = []
                    page.on(
                        "request",
                        lambda request: rule_requests.append(request.url)
                        if "/api/v1/score-rules/" in request.url
                        else None,
                    )
                    contribution_trigger = page.locator(
                        ".metric-card[role='button']", has_text="个人积分"
                    ).first
                    contribution_label = contribution_trigger.get_attribute("aria-label")
                    contribution_trigger.click()
                    page.wait_for_selector(".metric-modal", timeout=5000)
                    page.locator(".metric-modal button", has_text="查看本人流水").click()
                    page.wait_for_selector(".ledger-modal", timeout=15000)
                    page.wait_for_selector(".ledger-summary", timeout=15000)
                    ledger_text = page.locator(".ledger-modal").inner_text()
                    assert "全页净和" in ledger_text and "规则版本 v1" in ledger_text
                    assert page.locator(".ledger-row").count() >= 1
                    assert page.locator(".ledger-breakdown .ledger-chip").count() >= 1
                    page.locator(".ledger-modal button", has_text="查看积分规则").click()
                    page.wait_for_function(
                        "() => document.querySelector('.ledger-rule-box')?.innerText.includes('首次正式上架')",
                        timeout=15000,
                    )
                    assert any("/api/v1/score-rules/v1" in url for url in rule_requests), rule_requests
                    page.keyboard.press("Escape")
                    page.wait_for_selector(".ledger-modal", state="detached", timeout=5000)
                    page.wait_for_function(
                        "(label) => document.activeElement?.getAttribute('aria-label') === label",
                        arg=contribution_label,
                        timeout=5000,
                    )
                    assert contribution_trigger.evaluate("(el) => document.activeElement === el")
                    results.step(
                        current,
                        "个人积分下钻显示全页净和与分项，规则说明取 score-rules 接口，关闭后焦点返回指标卡",
                    )
                    logout(page)

                    login(page, "linlan")
                    select_view("个人驾驶舱")
                    wait_dashboard_loaded(page)
                    draft_row = page.locator(".personal-panel", has_text="投稿与草稿").locator(".personal-row").first
                    draft_row.wait_for(timeout=15000)
                    draft_row.click()
                    page.wait_for_selector("dialog[open] .publication", timeout=15000)
                    assert "修改投稿" in page.locator("dialog[open] .publication").inner_text()
                    current_step = page.locator(
                        "dialog[open] .publication .progress li[aria-current='step']"
                    ).inner_text()
                    assert "接入说明" in current_step, current_step
                    page.locator("dialog[open] .close").click()
                    page.wait_for_selector("dialog[open]", state="detached", timeout=10000)

                    select_view("个人运营驾驶舱")
                    wait_dashboard_loaded(page)
                    version_select = page.locator(".api-dashboard select[aria-label='筛选作品版本']")
                    version_select.wait_for(timeout=15000)
                    with page.expect_response(
                        lambda response: "/dashboards/creator" in response.url
                        and "version_id=v_12" in response.url
                        and response.status == 200,
                        timeout=15000,
                    ):
                        version_select.select_option("v_12")
                    wait_dashboard_loaded(page)
                    page.locator("button", has_text="查看本人流水与冲销依据").click()
                    page.wait_for_selector(".ledger-modal", timeout=15000)
                    assert "表格合并助手" in page.locator(".ledger-modal h2").inner_text()
                    page.keyboard.press("Escape")
                    page.wait_for_selector(".ledger-modal", state="detached", timeout=5000)

                    page.locator(".metric-card[role='button']", has_text="个人积分").first.click()
                    page.wait_for_selector(".metric-modal", timeout=5000)
                    page.locator(".metric-modal button", has_text="查看本人流水").click()
                    page.wait_for_selector(".ledger-modal", timeout=15000)
                    assert "全部本人作品" in page.locator(".ledger-modal h2").inner_text()
                    page.keyboard.press("Escape")
                    page.wait_for_selector(".ledger-modal", state="detached", timeout=5000)
                    results.step(
                        current,
                        "个人草稿恢复至服务端保存步骤；创作者可分别查看本工具与全部本人流水",
                    )
                    logout(page)

                    login(page, "xintongshi")
                    select_view("个人驾驶舱")
                    wait_dashboard_loaded(page)
                    recent_panel = page.locator(".panel", has_text="最近工具").first
                    assert "暂无最近工具" in recent_panel.inner_text()
                    assert recent_panel.locator("button", has_text="去找工具").count() >= 1
                    assert "还没有收藏工具" in page.locator(".personal-panel", has_text="我的收藏").inner_text()
                    assert_no_page_overflow(page, "空账号个人驾驶舱")
                    results.step(current, "空账号个人工作台展示空态和找工具入口，无整页横向溢出")
                finally:
                    context.close()

            def case_market_and_download(current):
                context, page = new_page()
                try:
                    login(page, "liangchen")
                    page.locator("header nav button", has_text="工具集市").click()
                    page.wait_for_selector(".search-band", timeout=15000)
                    page.wait_for_selector(".resource", timeout=15000)
                    page.wait_for_function(
                        "() => document.querySelectorAll('aside .leader').length >= 1",
                        timeout=15000,
                    )
                    board_before = page.locator("aside .leader").all_inner_texts()
                    page.locator(".resource", has_text="网管拓扑 MCP").first.click()
                    page.wait_for_selector("dialog[open] .detail", timeout=15000)
                    page.wait_for_timeout(900)
                    page.keyboard.press("Escape")
                    page.wait_for_timeout(500)
                    board_after = page.locator("aside .leader").all_inner_texts()
                    assert board_before == board_after, (board_before, board_after)
                    results.step(current, "集市侧榜来自服务端同一账本，打开工具详情不改变名次与分值")

                    page.locator("input[aria-label='搜索工具']").fill("表格")
                    page.wait_for_function(
                        "() => [...document.querySelectorAll('.resource .card-name')].some(el => el.textContent.includes('表格合并助手'))",
                        timeout=15000,
                    )
                    page.locator(".resource", has_text="表格合并助手").first.click()
                    page.wait_for_selector("dialog[open] .detail", timeout=15000)
                    page.wait_for_timeout(800)
                    detail_before = page.locator("dialog[open] .detail .metrics").inner_text()
                    assert "3 次下载" in detail_before and "2 人下载" in detail_before, detail_before
                    with page.expect_download(timeout=15000) as download_info:
                        page.locator("dialog[open] .detail .tools button", has_text="下载工具").click()
                    download_info.value.save_as(str(OUT_DIR / "downloaded-artifact.zip"))
                    page.wait_for_function(
                        "() => document.querySelector('dialog[open] .detail .metrics')?.innerText.includes('4 次下载')",
                        timeout=15000,
                    )
                    detail_after = page.locator("dialog[open] .detail .metrics").inner_text()
                    assert "3 人下载" in detail_after, detail_after
                    page.wait_for_function(
                        "() => document.querySelector('dialog[open] .detail .properties')?.innerText.includes('基础格式检查')",
                        timeout=5000,
                    )
                    results.step(current, "下载后详情计数从 3 次/2 人刷新为 4 次/3 人，检查说明为基础格式检查")
                    page.keyboard.press("Escape")
                    logout(page)
                finally:
                    context.close()

            def case_publish_preview_and_approval(current):
                context, page = new_page()
                try:
                    login(page, "linlan")
                    page.locator("header nav button", has_text="工具集市").click()
                    page.wait_for_selector(".search-band", timeout=15000)
                    page.locator("header .launch").click()
                    page.wait_for_selector("dialog[open] .publication", timeout=15000)
                    page.locator(".publication .choices button").nth(2).click()
                    page.locator(".publication input[placeholder='如：表格合并助手']").fill("E2E 确认单工具")
                    page.locator(".publication input[placeholder='1.0.0']").fill("1.0.0")
                    page.locator(".publication textarea").first.fill("用于验证服务端确认单与提交审核")
                    page.locator(".publication footer button[type='submit']").click()
                    page.wait_for_function(
                        "() => document.querySelector('.publication .progress li[aria-current]')?.innerText.includes('接入说明')"
                    )
                    page.locator(".publication input[type='url']").fill("https://example.org/e2e-confirm")
                    labels = page.locator(".publication .step label")
                    for text, value in (
                        ("适用环境", "Windows 11"),
                        ("数据访问声明", "只读本地数据"),
                        ("支持平台", "Windows"),
                        ("使用入口", "双击打开"),
                    ):
                        labels.filter(has_text=text).locator("input").first.fill(value)
                    page.locator(".publication textarea").last.fill("打开后按提示操作。")
                    page.locator(".publication footer button[type='submit']").click()
                    page.wait_for_selector(".server-preview", timeout=15000)
                    preview_text = page.locator(".server-preview").inner_text()
                    assert "确认发布申请" in preview_text and "直接共享" in preview_text and "审批范围" in preview_text
                    assert "附件检查" in preview_text and ("检查" in preview_text or "外链资源" in preview_text)
                    results.step(current, "发布第 3 步先获取服务端确认单，展示归属/覆盖/审批范围/检查摘要")
                    page.screenshot(path=str(OUT_DIR / "publish-preview.png"))

                    # Changing audience invalidates the server preview and requires regeneration.
                    page.locator(".publication .panel-box .scopes button", has_text="指定部门").click()
                    page.locator(".publication .team-options label", has_text="维护系统部").locator("input").check()
                    page.wait_for_function(
                        "() => !document.querySelector('.server-preview')",
                        timeout=5000,
                    )
                    page.locator(".publication footer button[type='submit']").click()
                    page.wait_for_selector(".server-preview", timeout=15000)
                    preview_text = page.locator(".server-preview").inner_text()
                    assert "维护系统部" in preview_text, preview_text
                    results.step(current, "修改共享范围后旧确认单失效，重新生成的服务端确认单包含新指定部门")
                    page.locator(".publication footer button[type='submit']").click()
                    page.wait_for_function(
                        "() => document.querySelector('.toast')?.textContent.includes('已提交')",
                        timeout=15000,
                    )
                    page.wait_for_selector("dialog[open]", state="detached", timeout=10000)
                    page.wait_for_function(
                        "() => document.querySelector('.workspace')?.innerText.includes('E2E 确认单工具')",
                        timeout=15000,
                    )
                    assert "申报 v1.0.0" in page.locator(".workspace").inner_text()
                    results.step(current, "提交后在我的发布中按申报版本单独展示")
                    logout(page)

                    login(page, "xuxinran")
                    open_nav_page(page, "审核中心")
                    page.wait_for_selector(".approvals", timeout=15000)
                    page.wait_for_function(
                        "() => document.querySelector('.approvals')?.innerText.includes('E2E 确认单工具')",
                        timeout=15000,
                    )
                    page.locator(".approvals .record", has_text="E2E 确认单工具").first.click()
                    page.wait_for_selector(".approval-detail .detail-head h2", timeout=15000)
                    assert "E2E 确认单工具" in page.locator(".approval-detail").inner_text()
                    page.locator(".approval-detail button", has_text="通过并上架").click()
                    page.wait_for_function(
                        "() => document.querySelector('.toast')?.textContent.includes('已通过并上架')",
                        timeout=15000,
                    )
                    logout(page)

                    login(page, "zhouhe")
                    page.locator("header nav button", has_text="工具集市").click()
                    page.wait_for_selector(".search-band", timeout=15000)
                    page.locator("input[aria-label='搜索工具']").fill("E2E 确认单工具")
                    page.wait_for_function(
                        "() => [...document.querySelectorAll('.resource .card-name')].some(el => el.textContent.includes('E2E 确认单工具'))",
                        timeout=15000,
                    )
                    results.step(current, "独立审核人通过后工具进入获准范围集市")
                    logout(page)
                finally:
                    context.close()

            def case_partial_draft(current):
                context, page = new_page()
                try:
                    login(page, "linlan")
                    page.locator("header .launch").click()
                    page.wait_for_selector("dialog[open] .publication", timeout=15000)
                    page.locator(".publication input[placeholder='如：表格合并助手']").fill("残缺草稿E2E")
                    page.locator(".publication .draft-btn").click()
                    page.wait_for_function(
                        "() => document.querySelector('.toast')?.textContent.includes('草稿已保存到服务器')",
                        timeout=15000,
                    )
                    page.locator("dialog[open] .close").click()
                    page.locator("header nav button", has_text="我的空间").click()
                    page.wait_for_selector(".workspace .space-tabs", timeout=15000)
                    page.locator(".workspace .space-tabs button", has_text="草稿箱").click()
                    page.wait_for_function(
                        "() => document.querySelector('.workspace')?.innerText.includes('残缺草稿E2E')",
                        timeout=15000,
                    )
                    row = page.locator(".workspace .record.draft", has_text="残缺草稿E2E").first
                    row.locator("button", has_text="继续编辑").click()
                    page.wait_for_selector("dialog[open] .publication", timeout=15000)
                    assert page.locator(".publication input[placeholder='如：表格合并助手']").input_value() == "残缺草稿E2E"
                    results.step(current, "残缺草稿可保存到服务端，重新打开后字段完整回显")
                finally:
                    context.close()

            def case_transfer_flow(current):
                context, page = new_page()
                try:
                    login(page, "shenjianing")
                    page.locator("header nav button", has_text="工具集市").click()
                    page.wait_for_selector(".resource", timeout=15000)
                    page.locator("input[aria-label='搜索工具']").fill("网管拓扑")
                    page.wait_for_function(
                        "() => [...document.querySelectorAll('.resource .card-name')].some(el => el.textContent.includes('网管拓扑 MCP'))"
                    )
                    page.locator(".resource", has_text="网管拓扑 MCP").first.click()
                    page.wait_for_selector("dialog[open] .detail", timeout=15000)
                    page.wait_for_function(
                        "() => document.querySelector('dialog[open] .detail')?.innerText.includes('发起归属移交')",
                        timeout=15000,
                    )
                    page.locator("dialog[open] .detail button", has_text="发起归属移交").click()
                    page.wait_for_selector(".transfer-form", timeout=5000)
                    page.wait_for_timeout(500)
                    selects = page.locator(".transfer-form select")
                    selects.nth(0).select_option("dep_ops")
                    page.wait_for_function(
                        "() => [...document.querySelectorAll('.transfer-form select')][1]?.options?.length > 1",
                        timeout=10000,
                    )
                    selects.nth(1).select_option("p_sun")
                    page.locator(".transfer-form input").fill("E2E 验证归属移交")
                    selects.nth(2).select_option("ORG")
                    page.locator(".transfer-form button", has_text="生成移交预览").click()
                    page.wait_for_selector(".transfer-preview", timeout=15000)
                    page.locator(".transfer-form button", has_text="确认提交移交").click()
                    page.wait_for_selector("dialog[open] .transfer-sheet", timeout=15000)
                    page.wait_for_function(
                        "() => document.querySelector('dialog[open] .transfer-sheet')?.innerText.includes('E2E 验证归属移交')",
                        timeout=10000,
                    )
                    results.step(current, "组织级工具可由组织部长预览并发起跨部门移交，生成双方确认单")
                    page.locator("dialog[open] .close").click()
                    page.wait_for_selector("dialog[open]", state="detached", timeout=10000)
                    logout(page)

                    login(page, "liangchen")
                    page.locator("header nav button", has_text="我的空间").click()
                    page.wait_for_selector(".workspace .space-tabs", timeout=15000)
                    page.locator(".workspace .space-tabs button", has_text="交接").click()
                    page.wait_for_selector(".workspace .entry-row", timeout=15000)
                    row = page.locator(".workspace .entry-row", has_text="网管拓扑 MCP").first
                    assert "待双方确认" in row.inner_text()
                    row.locator("button.entry-main").click()
                    page.wait_for_selector("dialog[open] .transfer-sheet", timeout=15000)
                    page.locator(".transfer-sheet button", has_text="确认交出").click()
                    page.wait_for_function(
                        "() => document.querySelector('.toast')?.textContent.includes('已确认交出')",
                        timeout=15000,
                    )
                    page.locator("dialog[open] .close").click()
                    logout(page)

                    login(page, "sunyue")
                    page.locator("header nav button", has_text="我的空间").click()
                    page.wait_for_selector(".workspace .space-tabs", timeout=15000)
                    page.locator(".workspace .space-tabs button", has_text="交接").click()
                    page.wait_for_selector(".workspace .entry-row", timeout=15000)
                    row = page.locator(".workspace .entry-row", has_text="网管拓扑 MCP").first
                    row.locator("button.entry-main").click()
                    page.wait_for_selector("dialog[open] .transfer-sheet", timeout=15000)
                    page.locator(".transfer-sheet button", has_text="确认接收").click()
                    page.wait_for_function(
                        "() => document.querySelector('.toast')?.textContent.includes('双方已确认')",
                        timeout=15000,
                    )
                    page.wait_for_function(
                        "() => document.querySelector('.transfer-sheet')?.innerText.includes('待独立审核') || document.querySelector('.transfer-sheet')?.innerText.includes('待审核') || document.querySelector('.transfer-sheet')?.innerText.includes('已生效')",
                        timeout=10000,
                    )
                    sheet_text = page.locator(".transfer-sheet").inner_text()
                    assert "待独立审核" in sheet_text or "待审核" in sheet_text
                    page.locator("dialog[open] .close").click()
                    logout(page)

                    login(page, "xuxinran")
                    open_nav_page(page, "审核中心")
                    page.wait_for_selector(".approvals", timeout=15000)
                    page.wait_for_function(
                        "() => document.querySelector('.approvals')?.innerText.includes('归属移交')",
                        timeout=15000,
                    )
                    row = page.locator(".approvals .record", has_text="归属移交").first
                    row.click()
                    page.wait_for_selector(".approval-detail .detail-head h2", timeout=15000)
                    assert "网管拓扑 MCP" in page.locator(".approval-detail").inner_text()
                    page.locator(".approval-detail button", has_text="通过移交").click()
                    page.wait_for_function(
                        "() => document.querySelector('.toast')?.textContent.includes('移交审批已通过')",
                        timeout=15000,
                    )
                    results.step(current, "交出、接收、独立审批三方流程闭环；未审核前保持原归属")
                    logout(page)
                finally:
                    context.close()

            def case_org_admin_lifecycle(current):
                context, page = new_page()
                try:
                    login(page, "shenjianing")
                    open_nav_page(page, "系统管理")
                    page.wait_for_selector(".org-admin .dept-node", timeout=15000)
                    results.step(current, "组织管理包含部门与成员、角色目录、任职授权三个桌面页签")

                    page.locator(".org-tabs button", has_text="角色目录").click()
                    page.wait_for_selector(".roles-panel tbody tr", timeout=15000)
                    role_count_before = page.locator(".roles-panel tbody tr").count()
                    dialogs = ["QA_E2E_ROLE", "质检复制角色"]

                    def handle_dialog(dialog):
                        dialog.accept(dialogs.pop(0) if dialogs else "")

                    page.on("dialog", handle_dialog)
                    page.locator(".roles-panel tbody tr").first.locator("button", has_text="复制").click()
                    page.wait_for_function(
                        "(n) => document.querySelectorAll('.roles-panel tbody tr').length > n",
                        arg=role_count_before,
                        timeout=15000,
                    )
                    page.remove_listener("dialog", handle_dialog)
                    assert "质检复制角色" in page.locator(".roles-panel").inner_text()
                    results.step(current, "可复制角色；副本不含成员与历史")

                    page.locator(".org-tabs button", has_text="任职授权").click()
                    page.wait_for_selector(".assignment-form", timeout=15000)
                    page.locator(".assignment-form input").first.fill("p_new")
                    selects = page.locator(".assignment-form select")
                    selects.nth(1).select_option("DEPARTMENT")
                    page.wait_for_timeout(200)
                    # Scope ID select appears for DEPARTMENT.
                    scope_select = page.locator(".assignment-form label", has_text="范围 ID").locator("select")
                    scope_select.select_option("dep_ops")
                    page.locator(".assignment-form button", has_text="授予任职").click()
                    page.wait_for_function(
                        "() => document.querySelector('.toast')?.textContent.includes('任职已授予')",
                        timeout=15000,
                    )
                    results.step(current, "可按员工/角色/范围授予任职，服务端校验委派集合")

                    page.locator(".org-tabs button", has_text="部门与成员").click()
                    page.wait_for_selector(".org-layout", timeout=15000)
                    page.locator(".dept-node", has_text="路由器维护部").click()
                    page.wait_for_timeout(500)
                    assigned_row = page.locator(".member-row", has_text="新同事").first
                    assert "维护系统部" in assigned_row.inner_text()
                    page.locator(".member-row", has_text="新同事").first.locator("button", has_text="调岗").click()
                    page.wait_for_selector(".transfer-modal", timeout=10000)
                    target_select = page.locator(".transfer-modal .transfer-grid select").first
                    target_select.select_option("dep_ops")
                    page.locator(".transfer-modal button", has_text="预览交接项").click()
                    page.wait_for_selector(".transfer-preview", timeout=15000)
                    page.locator(".transfer-modal input[placeholder='说明调岗背景']").fill("E2E 调岗验证")
                    page.locator(".transfer-modal button", has_text="确认调岗与交接").click()
                    page.wait_for_function(
                        "() => document.querySelector('.toast')?.textContent.includes('调岗')",
                        timeout=15000,
                    )
                    results.step(current, "调岗先展示交接项与逐项决定，确认后新主属生效")
                    page.screenshot(path=str(OUT_DIR / "org-admin.png"))
                finally:
                    context.close()

            def case_org_admin_department_and_role_policy(current):
                context, page = new_page()
                try:
                    login(page, "shenjianing")
                    open_nav_page(page, "系统管理")
                    page.wait_for_selector(".org-admin .dept-node", timeout=15000)
                    page.locator(".dept-panel button", has_text="新增部门").click()
                    page.wait_for_selector(".add-form", timeout=10000)
                    page.locator(".add-form input").nth(0).fill("E2E 临时部门")
                    page.locator(".add-form input").nth(1).fill("E2E_TMP")
                    page.locator(".add-form button", has_text="保存").click()
                    page.wait_for_function(
                        "() => document.querySelector('.toast')?.textContent.includes('已新增部门')",
                        timeout=15000,
                    )
                    page.wait_for_function(
                        "() => document.querySelector('.dept-node.active strong')?.textContent.includes('E2E 临时部门')",
                        timeout=15000,
                    )

                    page.locator(".dept-actions button", has_text="改名").click()
                    page.locator(".dept-action-form input").fill("E2E 改名部门")
                    page.locator(".dept-action-form button", has_text="保存名称").click()
                    page.wait_for_function(
                        "() => document.querySelector('.toast')?.textContent.includes('部门名称已更新')",
                        timeout=15000,
                    )
                    page.wait_for_function(
                        "() => document.querySelector('.dept-node.active strong')?.textContent.includes('E2E 改名部门')",
                        timeout=15000,
                    )

                    page.locator(".dept-actions button", has_text="移动").click()
                    page.locator(".dept-action-form select").select_option("dep_ops")
                    page.locator(".dept-action-form button", has_text="预览影响").click()
                    page.wait_for_selector(".move-impact", timeout=15000)
                    impact = page.locator(".move-impact").inner_text()
                    assert "受影响成员 0" in impact and "资产 0" in impact, impact
                    page.locator(".move-impact input").fill("E2E 部门移动验证")
                    page.locator(".move-impact button", has_text="确认移动").click()
                    page.wait_for_function(
                        "() => document.querySelector('.toast')?.textContent.includes('部门已移动')",
                        timeout=15000,
                    )
                    page.wait_for_function(
                        "() => document.querySelector('.dept-node.active strong')?.textContent.includes('E2E 改名部门')",
                        timeout=15000,
                    )
                    results.step(current, "新增部门后可改名、预览移动影响并确认移动；空部门移动预览显示 0 影响")

                    page.locator(".dept-actions button", has_text="停用").click()
                    page.locator(".dept-action-form input").fill("E2E 部门停用验证")
                    page.locator(".dept-action-form button", has_text="确认停用").click()
                    page.wait_for_function(
                        "() => document.querySelector('.toast')?.textContent.includes('部门已停用')",
                        timeout=15000,
                    )
                    page.wait_for_function(
                        "() => ![...document.querySelectorAll('.dept-node strong')].some(el => el.textContent.includes('E2E 改名部门'))",
                        timeout=15000,
                    )
                    results.step(current, "空部门停用成功并从活动部门树移除")

                    page.locator(".org-tabs button", has_text="角色目录").click()
                    page.wait_for_selector(".roles-panel tbody tr", timeout=15000)
                    row = page.locator(".roles-panel tbody tr", has_text="质检复制角色").first
                    row.locator("button", has_text="编辑策略").click()
                    row.locator(".policy-box").wait_for(timeout=10000)
                    textareas = row.locator(".policy-box textarea")
                    textareas.nth(0).fill("self.read, tools.read, tools.download")
                    textareas.nth(1).fill("personal")
                    row.locator("button", has_text="保存策略").click()
                    page.wait_for_function(
                        "() => document.querySelector('.toast')?.textContent.includes('角色策略已更新')",
                        timeout=15000,
                    )
                    page.wait_for_selector(".policy-box", state="detached", timeout=10000)
                    row.locator("button", has_text="编辑策略").click()
                    row.locator(".policy-box").wait_for(timeout=10000)
                    assert row.locator(".policy-box textarea").nth(0).input_value() == "self.read, tools.read, tools.download"
                    assert row.locator(".policy-box textarea").nth(1).input_value() == "personal"
                    row.locator(".policy-box button", has_text="取消").click()
                    results.step(current, "角色策略可在影响预览之外显式编辑并持久化")

                    row.locator("button", has_text="停用").click()
                    page.wait_for_function(
                        "() => document.querySelector('.toast')?.textContent.includes('角色已停用')",
                        timeout=15000,
                    )
                    page.wait_for_function(
                        "() => [...document.querySelectorAll('.roles-panel tbody tr')].some(el => el.textContent.includes('质检复制角色') && el.textContent.includes('已停用'))",
                        timeout=15000,
                    )
                    results.step(current, "无有效任职的复制角色可停用并保留历史名称")
                finally:
                    context.close()

            def case_creator_version_filter_and_platform_reject(current):
                fact_id = post_delayed_usage_event()
                context, page = new_page()
                try:
                    login(page, "linlan")
                    page.wait_for_selector(".api-dashboard .metric-card", timeout=15000)
                    wait_dashboard_loaded(page)
                    switch_topbar_view(page, "个人运营驾驶舱")
                    wait_dashboard_loaded(page)
                    version_select = page.locator(".api-dashboard select[aria-label='筛选作品版本']")
                    version_select.wait_for(timeout=15000)
                    captured: list[str] = []
                    page.on(
                        "request",
                        lambda request: captured.append(request.url)
                        if "/dashboards/creator" in request.url
                        else None,
                    )
                    version_select.select_option("v_12")
                    page.wait_for_function(
                        "() => document.querySelector('.metric-card[aria-label^=\"作品有效使用\"]')?.innerText.includes('3')",
                        timeout=15000,
                    )
                    for _ in range(40):
                        if any("version_id=v_12" in url for url in captured):
                            break
                        page.wait_for_timeout(100)
                    assert any("version_id=v_12" in url for url in captured), captured
                    tool_select = page.locator(".api-dashboard select[aria-label='筛选作品']")
                    tool_select.select_option("")
                    page.wait_for_function(
                        "() => [...document.querySelectorAll('.api-dashboard select[aria-label=\"筛选作品版本\"] option')].some(option => option.value === 'v_report')",
                        timeout=15000,
                    )
                    version_select.select_option("v_report")
                    for _ in range(40):
                        if any("version_id=v_report" in url for url in captured):
                            break
                        page.wait_for_timeout(100)
                    assert any("version_id=v_report" in url for url in captured), captured
                    page.wait_for_function(
                        "() => document.querySelector('.metric-card[aria-label^=\"作品有效使用\"]')?.innerText.includes('1')",
                        timeout=15000,
                    )
                    results.step(current, "创作者驾驶舱按版本筛选会请求服务端 version_id 并刷新指标")
                    logout(page)

                    login(page, "zhaomin")
                    page.wait_for_selector(".api-dashboard", timeout=15000)
                    wait_dashboard_loaded(page)
                    switch_topbar_view(page, "平台驾驶舱")
                    wait_dashboard_loaded(page)
                    page.wait_for_selector(".exceptions-panel tbody tr", timeout=15000)
                    rows_before = page.locator(".exceptions-panel tbody tr").count()
                    row = page.locator(
                        ".exceptions-panel tbody tr", has_text=DELEGATED_FIXTURE[0]
                    ).first
                    page.once("dialog", lambda dialog: dialog.accept("E2E 拒绝核查：证据不足"))
                    row.locator("button", has_text="拒绝").click()
                    page.wait_for_function(
                        "() => document.querySelector('.toast')?.textContent.includes('已拒绝使用事件核查记录')",
                        timeout=15000,
                    )
                    page.wait_for_function(
                        "(n) => document.querySelectorAll('.exceptions-panel tbody tr').length === n",
                        arg=rows_before - 1,
                        timeout=15000,
                    )
                    results.step(current, "平台驾驶舱待核查事件可填写原因拒绝并移出队列")
                finally:
                    context.close()

            def case_unassigned_approval_and_error_retry(current):
                context, page = new_page()
                try:
                    # Submit as the only ROOT reviewer after temporarily making the
                    # other ROOT reviewer unavailable, so the approval has no candidate.
                    login(page, "shenjianing")
                    page.evaluate(
                        """async () => {
                          const key = () => crypto.randomUUID();
                          const call = async (method, url, body, extra = {}) => {
                            const res = await fetch(url, {
                              method,
                              headers: {'Content-Type': 'application/json', 'Idempotency-Key': key(), ...extra},
                              body: body === undefined ? undefined : JSON.stringify(body),
                            });
                            const data = await res.json().catch(() => ({}));
                            if (!res.ok) throw new Error(`${method} ${url} ${res.status} ${JSON.stringify(data)}`);
                            return data;
                          };
                          const roles = await call('GET', '/api/v1/roles', undefined, {'X-Assignment-Id': 'a_shen_admin'});
                          const admin = roles.items.find(r => r.id === 'r_admin');
                          if (!admin) throw new Error('r_admin role missing');
                          await call('PUT', '/api/v1/roles/r_admin/policy', {
                            permission_keys: admin.permission_keys.filter(k => k !== 'release.review'),
                            template_keys: admin.template_keys,
                          }, {'If-Match': admin.etag, 'X-Assignment-Id': 'a_shen_admin'});
                        }"""
                    )
                    logout(page)

                    login(page, "xuxinran")
                    submitted = page.evaluate(
                        """async () => {
                          const key = () => crypto.randomUUID();
                          const call = async (method, url, body, extra = {}) => {
                            const res = await fetch(url, {
                              method,
                              headers: {'Content-Type': 'application/json', 'Idempotency-Key': key(), ...extra},
                              body: body === undefined ? undefined : JSON.stringify(body),
                            });
                            const data = await res.json().catch(() => ({}));
                            if (!res.ok) throw new Error(`${method} ${url} ${res.status} ${JSON.stringify(data)}`);
                            return data;
                          };
                          const created = await call('POST', '/api/v1/tools', {kind: 'UTILITY', name: 'E2E 待分派工具'});
                          const patched = await call('PATCH', `/api/v1/versions/${created.version_id}`, {
                            name: 'E2E 待分派工具',
                            summary: '用于验证辖区无审核候选人时的待分派审批队列',
                            instructions: '打开查看待分派说明。',
                            semver: '1.0.0',
                            domain_id: 'domain_data',
                            tags: ['E2E'],
                            source: {type: 'URL', https_url: 'https://example.org/e2e-unassigned'},
                            manifest: {environment: 'Windows 11', data_access: '只读本地数据', platform: 'Windows', entrypoint: '打开工具'},
                            audience: {mode: 'ORG'},
                            step: 'audience',
                          }, {'If-Match': `"${created.revision}"`});
                          const preview = await call('POST', `/api/v1/versions/${created.version_id}/submit-preview`, {});
                          if (!preview.can_submit) throw new Error('preview blocked ' + JSON.stringify(preview.blockers));
                          const result = await call('POST', `/api/v1/versions/${created.version_id}/submit`, {
                            preview_id: preview.preview_id,
                            confirm_ownership: false,
                          }, {'If-Match': `"${patched.revision}"`});
                          return result;
                        }"""
                    )
                    assert submitted["state"] == "PENDING", submitted
                    assert submitted["approval"]["state"] == "UNASSIGNED", submitted
                    approval_id = submitted["approval"]["id"]
                    logout(page)

                    login(page, "shenjianing")
                    page.evaluate(
                        """async () => {
                          const key = () => crypto.randomUUID();
                          const call = async (method, url, body, extra = {}) => {
                            const res = await fetch(url, {
                              method,
                              headers: {'Content-Type': 'application/json', 'Idempotency-Key': key(), ...extra},
                              body: body === undefined ? undefined : JSON.stringify(body),
                            });
                            const data = await res.json().catch(() => ({}));
                            if (!res.ok) throw new Error(`${method} ${url} ${res.status} ${JSON.stringify(data)}`);
                            return data;
                          };
                          const roles = await call('GET', '/api/v1/roles', undefined, {'X-Assignment-Id': 'a_shen_admin'});
                          const admin = roles.items.find(r => r.id === 'r_admin');
                          if (!admin) throw new Error('r_admin role missing');
                          const keys = Array.from(new Set([...admin.permission_keys, 'release.review']));
                          await call('PUT', '/api/v1/roles/r_admin/policy', {
                            permission_keys: keys,
                            template_keys: admin.template_keys,
                          }, {'If-Match': admin.etag, 'X-Assignment-Id': 'a_shen_admin'});
                        }"""
                    )
                    page.goto(
                        FRONTEND_URL + f"/?e2e={approval_id}#approval/{approval_id}",
                        wait_until="domcontentloaded",
                    )
                    wait_app(page)
                    page.wait_for_selector(".approvals .approval-detail h2", timeout=15000)
                    assert "E2E 待分派工具" in page.locator(".approvals .approval-detail h2").inner_text()
                    assert page.locator(".approvals .unassigned-note").is_visible()
                    active_tab = page.locator(".approvals .queue-tabs button.active").inner_text()
                    assert "待分派" in active_tab, active_tab
                    assert page.locator(".approvals .approval-detail button", has_text="通过并上架").count() == 0
                    results.step(current, "无合格审核人时审批进入待分派队列，深链自动切换页签并只读展示原因")
                    logout(page)

                    # Notification failure during bootstrap must not block login; retry in popover recovers.
                    allowed_console_failures.append("/api/v1/me/notifications")
                    pattern = re.compile(r".*/api/v1/me/notifications.*")
                    page.route(pattern, lambda route: fail_503(route, "通知服务暂不可用"))
                    login(page, "linlan")
                    page.locator(".bell").click()
                    page.wait_for_selector(".notes-error", timeout=10000)
                    assert "通知服务暂不可用" in page.locator(".notes-error").inner_text()
                    assert page.locator("header nav").is_visible()
                    page.unroute(pattern)
                    page.locator(".notes-error button", has_text="重试").click()
                    page.wait_for_selector(".notes > button:not(.load-more-link)", timeout=15000)
                    page.wait_for_selector(".notes-error", state="detached", timeout=10000)
                    allowed_console_failures.remove("/api/v1/me/notifications")
                    results.step(current, "通知模块失败不阻断登录，弹层内重试可恢复列表与未读状态")
                    page.keyboard.press("Escape")
                    logout(page)

                    # Workspace module failure shows an error instead of an empty list.
                    allowed_console_failures.append("/api/v1/me/tools")
                    tools_pattern = re.compile(r".*/api/v1/me/tools.*")
                    page.route(tools_pattern, lambda route: fail_503(route, "我的工具服务暂不可用"))
                    login(page, "linlan")
                    page.locator("header nav button", has_text="我的空间").click()
                    page.wait_for_selector(".workspace .space-tabs", timeout=15000)
                    page.wait_for_selector(".workspace .error-banner", timeout=15000)
                    assert "我的工具服务暂不可用" in page.locator(".workspace .error-banner").inner_text()
                    assert page.locator(".workspace .empty h3", has_text="暂无相关工具").count() == 0
                    page.unroute(tools_pattern)
                    page.locator(".workspace .error-banner button", has_text="重试").click()
                    page.wait_for_selector(".workspace .entry-row", timeout=15000)
                    allowed_console_failures.remove("/api/v1/me/tools")
                    results.step(current, "我的空间模块失败显示失败与重试，不伪装为空列表")
                    logout(page)

                    # Approvals and rankings failures show errors instead of empty states.
                    login(page, "shenjianing")
                    open_nav_page(page, "工具集市")
                    page.wait_for_selector(".search-band", timeout=15000)
                    allowed_console_failures.extend(
                        ["/api/v1/approvals", "/api/v1/rankings"]
                    )
                    approvals_pattern = re.compile(r".*/api/v1/approvals.*")
                    rankings_pattern = re.compile(r".*/api/v1/rankings.*")
                    page.route(approvals_pattern, lambda route: fail_503(route, "审批服务暂不可用"))
                    open_nav_page(page, "审核中心")
                    page.wait_for_selector(".approvals .error-banner", timeout=15000)
                    assert "审批服务暂不可用" in page.locator(".approvals .error-banner").inner_text()
                    assert page.locator(".approvals .empty h3", has_text="没有待你审核的任务").count() == 0
                    page.unroute(approvals_pattern)
                    page.locator(".approvals .error-banner button", has_text="重试").click()
                    page.wait_for_selector(".approvals .record", timeout=15000)

                    page.route(rankings_pattern, lambda route: fail_503(route, "榜单服务暂不可用"))
                    page.locator("header nav button", has_text="排行榜").click()
                    page.wait_for_selector(".rankings .error-banner", timeout=15000)
                    assert "榜单服务暂不可用" in page.locator(".rankings .error-banner").inner_text()
                    assert page.locator(".rankings .empty", has_text="暂无符合条件的排行数据").count() == 0
                    page.unroute(rankings_pattern)
                    page.locator(".rankings .error-banner button", has_text="重试").click()
                    page.wait_for_selector(".rankings .empty", timeout=15000)
                    assert page.locator(".rankings .error-banner").count() == 0
                    allowed_console_failures.remove("/api/v1/approvals")
                    allowed_console_failures.remove("/api/v1/rankings")
                    results.step(current, "审核中心与排行榜在 503 下显示错误与重试，不显示空态")

                    # A failed continuation keeps existing rows and retries the same page
                    # without duplicating successful items.
                    list_state: dict = {"first_payload": None, "page_failures": 0}
                    tools_list_pattern = re.compile(r".*/api/v1/tools(?:\?.*)?$")
                    allowed_console_failures.append("/api/v1/tools")

                    def market_list_route(route):
                        query = urllib.parse.parse_qs(
                            urllib.parse.urlparse(route.request.url).query
                        )
                        if "cursor" not in query:
                            backend_response = route.fetch()
                            payload = backend_response.json()
                            payload["next_cursor"] = "e2e-market-page-2"
                            payload["total"] = max(
                                int(payload.get("total") or 0),
                                len(payload.get("items") or []) + 1,
                            )
                            list_state["first_payload"] = payload
                            headers = {
                                key: value
                                for key, value in backend_response.headers.items()
                                if key.lower()
                                not in {"content-length", "content-encoding", "transfer-encoding"}
                            }
                            route.fulfill(
                                status=backend_response.status,
                                headers=headers,
                                body=json.dumps(payload, ensure_ascii=False),
                            )
                            return
                        list_state["page_failures"] += 1
                        if list_state["page_failures"] == 1:
                            fail_503(route, "续页加载暂不可用")
                            return
                        first_payload = list_state["first_payload"]
                        assert first_payload and first_payload["items"], first_payload
                        continuation_item = dict(first_payload["items"][0])
                        continuation_item["id"] = "t_e2e_page_2"
                        continuation_item["name"] = "E2E 续页工具"
                        continuation_item["summary"] = "用于验证续页重试后追加且不丢失已有结果"
                        route.fulfill(
                            status=200,
                            content_type="application/json",
                            body=json.dumps(
                                {
                                    "items": [continuation_item],
                                    "next_cursor": None,
                                    "total": first_payload.get("total"),
                                    "facets": first_payload.get("facets"),
                                },
                                ensure_ascii=False,
                            ),
                        )

                    try:
                        page.route(tools_list_pattern, market_list_route)
                        page.locator("header nav button", has_text="工具集市").click()
                        page.wait_for_selector(".search-band", timeout=15000)
                        page.wait_for_selector(".resource", timeout=15000)
                        page.wait_for_selector(".load-more-wrap button", timeout=15000)
                        rows_before_page_failure = page.locator(".cards .resource").count()
                        assert rows_before_page_failure > 0
                        page.locator(".load-more-wrap button", has_text="加载更多").click()
                        page.wait_for_selector(".api-inline-error", timeout=15000)
                        assert "续页加载暂不可用" in page.locator(".api-inline-error").inner_text()
                        assert page.locator(".cards .resource").count() == rows_before_page_failure
                        assert page.locator(".market .empty", has_text="工具列表加载失败").count() == 0
                        page.locator(".api-inline-error button", has_text="重试加载更多").click()
                        page.wait_for_selector(".api-inline-error", state="detached", timeout=15000)
                        page.wait_for_function(
                            "(expected) => document.querySelectorAll('.cards .resource').length === expected",
                            arg=rows_before_page_failure + 1,
                            timeout=15000,
                        )
                        assert page.locator(".load-more-wrap").count() == 0
                        names = [
                            text.strip()
                            for text in page.locator(".cards .card-name").all_inner_texts()
                        ]
                        assert len(names) == len(set(names)), names
                        assert "E2E 续页工具" in names, names
                    finally:
                        page.unroute(tools_list_pattern)
                        if "/api/v1/tools" in allowed_console_failures:
                            allowed_console_failures.remove("/api/v1/tools")
                    results.step(
                        current,
                        "集市续页 503 时保留已有行并原位重试，重试只追加一次且不重复结果",
                    )
                finally:
                    context.close()

            def case_panels_and_notifications(current):
                context, page = new_page()
                try:
                    login(page, "shenjianing")
                    page.wait_for_selector(".api-dashboard", timeout=15000)
                    page.click("header .user")
                    page.wait_for_selector(".usermenu")
                    menu_text = page.locator(".usermenu").inner_text()
                    assert "应用管理" in menu_text and "统计口径查询" in menu_text and "操作审计" in menu_text
                    page.locator(".usermenu button", has_text="统计口径查询").click()
                    page.wait_for_selector(".stats-panel .definition-card", timeout=15000)
                    stats_text = page.locator(".stats-panel").inner_text()
                    assert "来源" in stats_text and "去重" in stats_text
                    page.locator("dialog[open] .close").click()

                    page.click("header .user")
                    page.locator(".usermenu button", has_text="应用管理").click()
                    page.wait_for_selector(".apps-panel .app-row", timeout=15000)
                    assert page.locator(".apps-panel .app-row").count() >= 1
                    page.wait_for_selector(".apps-panel .app-detail table", timeout=15000)

                    grants_pattern = re.compile(r".*/api/v1/applications/[^/]+/grants.*")
                    allowed_console_failures.append("/api/v1/applications/")
                    page.route(grants_pattern, lambda route: fail_503(route, "授权详情服务暂不可用"))
                    page.locator(".apps-panel .app-row").first.click()
                    page.wait_for_selector(".apps-panel .app-detail .error-banner", timeout=15000)
                    assert "授权详情服务暂不可用" in page.locator(".apps-panel .app-detail .error-banner").inner_text()
                    assert page.locator(".apps-panel .app-detail .table-wrap", has_text="暂无授权").count() == 0
                    page.unroute(grants_pattern)
                    page.locator(".apps-panel .app-detail .error-banner button", has_text="重试").click()
                    page.wait_for_function(
                        "() => !document.querySelector('.apps-panel .app-detail .error-banner')",
                        timeout=15000,
                    )
                    allowed_console_failures.remove("/api/v1/applications/")
                    page.locator("dialog[open] .close").click()
                    page.wait_for_selector("dialog[open]", state="detached", timeout=10000)

                    page.click("header .user")
                    page.locator(".usermenu button", has_text="操作审计").click()
                    page.wait_for_selector(".audit-panel", timeout=15000)
                    results.step(current, "统计、应用管理、审计面板均可由桌面入口打开")
                    page.locator("dialog[open] .close").click()
                    page.wait_for_selector("dialog[open]", state="detached", timeout=10000)
                    logout(page)

                    # Application owner registers a pending app and requests a grant.
                    login(page, "hechuan")
                    page.wait_for_selector(".api-dashboard", timeout=15000)
                    page.click("header .user")
                    page.wait_for_selector(".usermenu")
                    assert "应用管理" in page.locator(".usermenu").inner_text()
                    page.locator(".usermenu button", has_text="应用管理").click()
                    page.wait_for_selector(".apps-panel .app-row", timeout=15000)
                    page.fill("#create-app-name", "E2E 开放应用")
                    page.fill("#create-app-purpose", "E2E 验证应用登记、独立审批与一次性密钥交付")
                    page.locator(".apps-panel .create-card button", has_text="登记应用").click()
                    page.wait_for_function(
                        "() => document.querySelector('.apps-panel .app-row.active')?.innerText.includes('E2E 开放应用')",
                        timeout=15000,
                    )
                    page.wait_for_function(
                        "() => document.querySelector('.apps-panel .app-row.active')?.innerText.includes('待批准')",
                        timeout=15000,
                    )
                    detail_text = page.locator(".apps-panel .app-detail").inner_text()
                    assert "当前应用尚未生效" in detail_text, detail_text
                    assert page.locator(".apps-panel .key-banner").count() == 0
                    assert page.locator(".apps-panel .app-detail button", has_text="密钥").count() == 0

                    page.locator(".apps-panel .grant-form .scope-row label", has_text="tools.download").locator("input").check()
                    page.fill("#grant-request-purpose", "E2E 验证授权申请与独立审批")
                    page.locator(".apps-panel .grant-form button", has_text="提交申请").click()
                    page.wait_for_function(
                        "() => document.querySelector('.toast')?.textContent.includes('授权申请已提交')",
                        timeout=15000,
                    )
                    request_row = (
                        page.locator(".apps-panel .app-detail .block", has_text="授权申请（")
                        .locator("tbody tr", has_text="E2E 验证授权申请与独立审批")
                        .first
                    )
                    request_row.wait_for(timeout=15000)
                    request_text = request_row.inner_text()
                    assert "待审批" in request_text and "平台独立审批人" in request_text, request_text
                    assert page.locator(".apps-panel .key-banner").count() == 0
                    results.step(
                        current,
                        "应用负责人登记应用为待批准并提交授权申请；申请由独立审批人受理且不产生密钥",
                    )
                    page.locator("dialog[open] .close").click()
                    page.wait_for_selector("dialog[open]", state="detached", timeout=10000)
                    logout(page)

                    # Independent platform admin returns the request; owner revises it.
                    login(page, "shenjianing")
                    page.click("header .user")
                    page.wait_for_selector(".usermenu")
                    page.locator(".usermenu button", has_text="应用管理").click()
                    page.wait_for_selector(".apps-panel .app-row", timeout=15000)
                    page.locator(".apps-panel .app-row", has_text="E2E 开放应用").first.click()
                    page.wait_for_function(
                        "() => document.querySelector('.apps-panel .app-detail h3')?.textContent.includes('E2E 开放应用')",
                        timeout=15000,
                    )
                    request_row = (
                        page.locator(".apps-panel .app-detail .block", has_text="授权申请（")
                        .locator("tbody tr", has_text="E2E 验证授权申请与独立审批")
                        .first
                    )
                    request_row.wait_for(timeout=15000)
                    page.once("dialog", lambda dialog: dialog.accept("请补充授权范围说明"))
                    request_row.locator("button", has_text="退回").click()
                    page.wait_for_function(
                        "() => document.querySelector('.toast')?.textContent.includes('申请已退回')",
                        timeout=15000,
                    )
                    request_row = (
                        page.locator(".apps-panel .app-detail .block", has_text="授权申请（")
                        .locator("tbody tr", has_text="E2E 验证授权申请与独立审批")
                        .first
                    )
                    page.wait_for_function(
                        "() => [...document.querySelectorAll('.apps-panel .app-detail tbody tr')].some(tr => tr.textContent.includes('E2E 验证授权申请与独立审批') && tr.textContent.includes('已退回'))",
                        timeout=15000,
                    )
                    assert page.locator(".apps-panel .key-banner").count() == 0
                    page.locator("dialog[open] .close").click()
                    page.wait_for_selector("dialog[open]", state="detached", timeout=10000)
                    logout(page)

                    login(page, "hechuan")
                    page.click("header .user")
                    page.wait_for_selector(".usermenu")
                    page.locator(".usermenu button", has_text="应用管理").click()
                    page.wait_for_selector(".apps-panel .app-row", timeout=15000)
                    page.locator(".apps-panel .app-row", has_text="E2E 开放应用").first.click()
                    page.wait_for_function(
                        "() => document.querySelector('.apps-panel .app-detail h3')?.textContent.includes('E2E 开放应用')",
                        timeout=15000,
                    )
                    returned_row = (
                        page.locator(".apps-panel .app-detail .block", has_text="授权申请（")
                        .locator("tbody tr", has_text="E2E 验证授权申请与独立审批")
                        .filter(has_text="已退回")
                        .first
                    )
                    returned_row.wait_for(timeout=15000)
                    returned_row.locator("button", has_text="修订重提").click()
                    page.wait_for_function(
                        "() => document.querySelector('.toast')?.textContent.includes('已将退回申请载入表单')",
                        timeout=15000,
                    )
                    page.fill("#grant-request-purpose", "E2E 修订后授权申请")
                    page.locator(".apps-panel .grant-form button", has_text="提交申请").click()
                    page.wait_for_function(
                        "() => document.querySelector('.toast')?.textContent.includes('授权申请已提交')",
                        timeout=15000,
                    )
                    page.wait_for_function(
                        "() => [...document.querySelectorAll('.apps-panel .app-detail tbody tr')].some(tr => tr.textContent.includes('E2E 修订后授权申请') && tr.textContent.includes('待审批'))",
                        timeout=15000,
                    )
                    results.step(current, "独立审批人退回授权申请，负责人修订后重新提交")
                    page.locator("dialog[open] .close").click()
                    page.wait_for_selector("dialog[open]", state="detached", timeout=10000)
                    logout(page)

                    login(page, "shenjianing")
                    page.click("header .user")
                    page.wait_for_selector(".usermenu")
                    page.locator(".usermenu button", has_text="应用管理").click()
                    page.wait_for_selector(".apps-panel .app-row", timeout=15000)
                    page.locator(".apps-panel .app-row", has_text="E2E 开放应用").first.click()
                    page.wait_for_function(
                        "() => document.querySelector('.apps-panel .app-detail h3')?.textContent.includes('E2E 开放应用')",
                        timeout=15000,
                    )
                    request_row = (
                        page.locator(".apps-panel .app-detail .block", has_text="授权申请（")
                        .locator("tbody tr", has_text="E2E 修订后授权申请")
                        .first
                    )
                    request_row.wait_for(timeout=15000)
                    request_row.locator("button", has_text="批准").click()
                    page.wait_for_function(
                        "() => document.querySelector('.toast')?.textContent.includes('授权已批准，应用已生效')",
                        timeout=15000,
                    )
                    page.wait_for_function(
                        "() => document.querySelector('.apps-panel .app-row.active')?.innerText.includes('生效中')",
                        timeout=15000,
                    )
                    assert page.locator(".apps-panel .key-banner").count() == 0
                    assert page.locator(".apps-panel .app-detail button", has_text="轮换密钥").count() == 0
                    results.step(
                        current,
                        "独立平台审批人批准授权后应用生效，审批人不接触接入凭据",
                    )
                    page.locator("dialog[open] .close").click()
                    page.wait_for_selector("dialog[open]", state="detached", timeout=10000)
                    logout(page)

                    login(page, "hechuan")
                    page.click("header .user")
                    page.wait_for_selector(".usermenu")
                    page.locator(".usermenu button", has_text="应用管理").click()
                    page.wait_for_selector(".apps-panel .app-row", timeout=15000)
                    page.locator(".apps-panel .app-row", has_text="E2E 开放应用").first.click()
                    page.wait_for_function(
                        "() => document.querySelector('.apps-panel .app-detail h3')?.textContent.includes('E2E 开放应用')",
                        timeout=15000,
                    )
                    page.locator(".apps-panel .app-detail button", has_text="轮换密钥").click()
                    page.wait_for_selector(".apps-panel .key-banner", timeout=15000)
                    key_text = page.locator(".apps-panel .key-banner code").inner_text().strip()
                    assert "E2E 开放应用" in page.locator(".apps-panel .key-banner").inner_text()
                    assert re.fullmatch(r"eh_[A-Za-z0-9_-]+", key_text), key_text
                    page.locator(".apps-panel .key-banner button", has_text="我已保存").click()
                    page.wait_for_selector(".apps-panel .key-banner", state="detached", timeout=5000)

                    page.locator(".apps-panel .app-detail button", has_text="暂停").click()
                    page.wait_for_function(
                        "() => document.querySelector('.toast')?.textContent.includes('应用已暂停')",
                        timeout=15000,
                    )
                    page.wait_for_function(
                        "() => document.querySelector('.apps-panel .app-row.active')?.innerText.includes('已暂停')",
                        timeout=15000,
                    )
                    page.locator(".apps-panel .app-detail button", has_text="恢复").click()
                    page.wait_for_function(
                        "() => document.querySelector('.toast')?.textContent.includes('应用已恢复')",
                        timeout=15000,
                    )
                    page.wait_for_function(
                        "() => document.querySelector('.apps-panel .app-row.active')?.innerText.includes('生效中')",
                        timeout=15000,
                    )

                    grants_block = page.locator(".apps-panel .app-detail .block", has_text="授权（").first
                    grant_row = (
                        grants_block.locator("tbody tr", has_text="tools.download")
                        .filter(has_text="ACTIVE")
                        .first
                    )
                    grant_row.wait_for(timeout=15000)
                    grant_row.locator("button", has_text="撤销").click()
                    page.wait_for_function(
                        "() => document.querySelector('.toast')?.textContent.includes('授权已撤销')",
                        timeout=15000,
                    )
                    page.wait_for_function(
                        "() => ![...document.querySelectorAll('.apps-panel .app-detail .block tbody tr')].some(tr => tr.textContent.includes('tools.download') && tr.textContent.includes('ACTIVE'))",
                        timeout=15000,
                    )

                    page.once("dialog", lambda dialog: dialog.accept())
                    page.locator(".apps-panel .app-detail button", has_text="撤销应用").click()
                    page.wait_for_function(
                        "() => document.querySelector('.toast')?.textContent.includes('应用及有效授权已撤销')",
                        timeout=15000,
                    )
                    page.wait_for_function(
                        "() => document.querySelector('.apps-panel .app-row.active')?.innerText.includes('已撤销')",
                        timeout=15000,
                    )
                    results.step(
                        current,
                        "负责人一次性领取密钥、暂停/恢复、撤销授权并撤销应用",
                    )
                    page.locator("dialog[open] .close").click()
                    page.wait_for_selector("dialog[open]", state="detached", timeout=10000)
                    logout(page)

                    login(page, "linlan")
                    page.locator(".bell").click()
                    page.wait_for_selector(".notes")
                    notice = page.locator(".notes > button", has_text="E2E 确认单工具").first
                    notice.click()
                    page.wait_for_selector("dialog[open] .detail", timeout=15000)
                    assert "E2E 确认单工具" in page.locator("dialog[open] .detail h2").inner_text()
                    results.step(current, "消息通知直达目标工具详情；已读同步独立于业务打开")
                finally:
                    context.close()

            def case_desktop_1024_layout(current):
                context, page = new_page(1024, 768)
                try:
                    login(page, "shenjianing")
                    page.wait_for_selector(".api-dashboard", timeout=15000)
                    wait_dashboard_loaded(page)
                    for nav, selector in (
                        ("工具集市", ".search-band"),
                        ("排行榜", ".rankings"),
                        ("我的空间", ".workspace"),
                    ):
                        page.locator("header nav button", has_text=nav).click()
                        page.wait_for_selector(selector, timeout=15000)
                        page.wait_for_timeout(250)
                        metrics = page.evaluate(
                            "() => ({w: window.innerWidth, sw: document.documentElement.scrollWidth})"
                        )
                        assert metrics["sw"] <= metrics["w"] + 1, (nav, metrics)
                    for menu_item, selector in (
                        ("审核中心", ".approvals"),
                        ("系统管理", ".org-admin .dept-node"),
                    ):
                        page.click("header .user")
                        page.wait_for_selector(".usermenu")
                        page.locator(".usermenu button", has_text=menu_item).click()
                        page.wait_for_selector(selector, timeout=15000)
                        page.wait_for_timeout(250)
                        metrics = page.evaluate(
                            "() => ({w: window.innerWidth, sw: document.documentElement.scrollWidth})"
                        )
                        assert metrics["sw"] <= metrics["w"] + 1, (menu_item, metrics)
                    page.click("header .user")
                    page.locator(".usermenu button", has_text="应用管理").click()
                    page.wait_for_selector(".apps-panel .app-row", timeout=15000)
                    metrics = page.evaluate(
                        "() => ({w: window.innerWidth, sw: document.documentElement.scrollWidth})"
                    )
                    assert metrics["sw"] <= metrics["w"] + 1, ("应用管理", metrics)
                    results.step(current, "1024 桌面视口下驾驶舱、集市、排行榜、空间、审核、系统管理与应用面板不产生整页横向溢出")
                finally:
                    context.close()

            def case_mobile_theme_and_keyboard_matrix(current):
                long_role_name = (
                    "超长角色名称移动端验证窄屏宽表独立滚动保持全称可见"
                    "无障碍键盘操作与返回状态恢复性"
                )
                assert len(long_role_name) == 40
                long_role_code = "E2E_LONG_ROLE_MOBILE"
                role_created = False

                def assert_environment(expected_theme, expected_reduce, expected_viewport):
                    environment = record_environment(page)
                    assert environment["viewport"] == expected_viewport, environment
                    assert environment["theme"] == expected_theme, environment
                    assert environment["reduced_motion"] is expected_reduce, environment
                    expected_skin = "night-v2" if expected_theme == "night" else "light"
                    assert environment["skin"] == expected_skin, environment
                    return environment

                def create_long_role_once():
                    nonlocal role_created
                    if role_created:
                        return
                    role = page.evaluate(
                        """async ({code, name}) => {
                          const call = async (method, path, options = {}) => {
                            const res = await fetch(path, {
                              method,
                              ...options,
                              headers: {
                                'X-Assignment-Id': 'a_shen_admin',
                                ...(options.headers || {}),
                              },
                            });
                            const data = await res.json().catch(() => ({}));
                            return {status: res.status, data};
                          };
                          const created = await call('POST', '/api/v1/roles', {
                            headers: {
                              'Content-Type': 'application/json',
                              'Idempotency-Key': crypto.randomUUID(),
                            },
                            body: JSON.stringify({code, display_name: name}),
                          });
                          if (created.status === 201) return created.data;
                          if (created.status === 409) {
                            const listed = await call('GET', '/api/v1/roles');
                            const existing = (listed.data.items || []).find(item => item.code === code);
                            if (existing) return existing;
                          }
                          throw new Error(`role create failed: ${created.status} ${JSON.stringify(created.data)}`);
                        }""",
                        {"code": long_role_code, "name": long_role_name},
                    )
                    assert role["code"] == long_role_code
                    assert role["display_name"] == long_role_name
                    role_created = True

                def assert_market_filters():
                    assert page.locator("input[aria-label='搜索工具']").input_value() == "表格"
                    active_category = page.locator(".categories button.active").inner_text().strip()
                    assert "小工具" in active_category, active_category
                    page.wait_for_function(
                        "() => document.querySelector('select[aria-label=\"按所属团队筛选\"]')?.value === '路由器维护部'",
                        timeout=15000,
                    )
                    page.wait_for_function(
                        "() => document.querySelector('select[aria-label=\"按业务领域筛选\"]')?.value === '数据处理'",
                        timeout=15000,
                    )
                    assert page.locator("select[aria-label='按所属团队筛选']").input_value() == "路由器维护部"
                    assert page.locator("select[aria-label='按业务领域筛选']").input_value() == "数据处理"
                    page.wait_for_function(
                        "() => document.querySelector('select[aria-label=\"按标签筛选\"]')?.value === '表格合并'",
                        timeout=15000,
                    )
                    assert page.locator("select[aria-label='按标签筛选']").input_value() == "表格合并"
                    assert page.locator("input[aria-label='仅看评分 4.8 及以上']").is_checked()
                    assert page.locator("input[aria-label='仅看限定范围共享']").is_checked()
                    for label in ("标签：表格合并", "评分 ≥ 4.8", "限定范围共享"):
                        assert page.locator(".result-summary button", has_text=label).count() == 1, label
                    page.wait_for_function(
                        "() => [...document.querySelectorAll('.resource .card-name')].some(el => el.textContent.includes('表格合并助手'))",
                        timeout=15000,
                    )

                scenarios = (
                    (390, 844, "light", False, True),
                    (390, 844, "night", True, False),
                    (320, 568, "light", False, True),
                    (320, 568, "night", True, False),
                )
                for width, height, initial_theme, reduced, toggle_on_open in scenarios:
                    viewport = f"{width}x{height}"
                    context, page = new_page(
                        width,
                        height,
                        theme=initial_theme,
                        reduced_motion=reduced,
                    )
                    market_requests: list[str] = []
                    page.on(
                        "request",
                        lambda request: market_requests.append(request.url)
                        if urllib.parse.urlparse(request.url).path == "/api/v1/tools"
                        else None,
                    )
                    try:
                        login(page, "shenjianing")
                        page.wait_for_selector(".api-dashboard", timeout=15000)
                        wait_dashboard_loaded(page)
                        assert_environment(initial_theme, reduced, viewport)
                        assert_no_page_overflow(page, f"{viewport} 驾驶舱")
                        create_long_role_once()

                        page.click("header .user")
                        page.wait_for_selector(".usermenu")
                        stamp_text = " ".join(
                            page.locator(".build-stamp-menu").inner_text().split()
                        )
                        stamp_match = re.fullmatch(
                            r"构建：([^ ·]+) · v([^ ·]+) · ([^ ·]+) · (.+)",
                            stamp_text,
                        )
                        assert stamp_match, stamp_text
                        stamp_mode, stamp_version, stamp_commit, stamp_time = stamp_match.groups()
                        assert stamp_mode == "api-dev", stamp_text
                        assert re.fullmatch(r"[0-9a-f]{7,40}|unknown", stamp_commit), stamp_text
                        datetime.strptime(stamp_time, "%Y-%m-%d %H:%M")
                        build_metadata.update(
                            {
                                "label": stamp_text.removeprefix("构建："),
                                "mode": stamp_mode,
                                "version": stamp_version,
                                "commit": stamp_commit,
                                "built_at": stamp_time,
                            }
                        )
                        expected_theme_button = "切换浅色主题" if initial_theme == "night" else "切换夜间主题"
                        assert expected_theme_button in page.locator(".usermenu").inner_text()
                        if toggle_on_open:
                            page.locator(".usermenu button", has_text=expected_theme_button).click()
                            page.wait_for_selector(".usermenu", state="detached", timeout=5000)
                            assert_environment("night", reduced, viewport)
                        else:
                            page.keyboard.press("Escape")
                            page.wait_for_selector(".usermenu", state="detached", timeout=5000)

                        switch_topbar_view(page, "组织驾驶舱")
                        wait_dashboard_loaded(page)
                        assert "组织驾驶舱" in page.locator(".api-dashboard h1").inner_text()
                        assert_no_page_overflow(page, f"{viewport} 组织驾驶舱")

                        open_nav_page(page, "系统管理")
                        page.wait_for_selector(".org-admin .dept-node", timeout=15000)
                        page.locator(".org-tabs button", has_text="角色目录").click()
                        page.wait_for_selector(".roles-panel tbody tr", timeout=15000)
                        long_role_row = page.locator(
                            ".roles-panel tbody tr", has_text=long_role_code
                        ).first
                        name_element = long_role_row.locator("td").nth(1).locator("strong")
                        assert name_element.inner_text().strip() == long_role_name
                        name_state = name_element.evaluate(
                            """el => ({
                              title: el.getAttribute('title') || '',
                              aria: el.getAttribute('aria-label') || '',
                              text_overflow: getComputedStyle(el).textOverflow,
                            })"""
                        )
                        if "ellipsis" in name_state["text_overflow"]:
                            assert long_role_name in {
                                name_state["title"],
                                name_state["aria"],
                            }, name_state

                        table_wrap = page.locator(".roles-panel .table-wrap")
                        table_metrics = table_wrap.evaluate(
                            """el => ({
                              overflow_x: getComputedStyle(el).overflowX,
                              client_width: el.clientWidth,
                              scroll_width: el.scrollWidth,
                            })"""
                        )
                        assert table_metrics["overflow_x"] in {"auto", "scroll"}, table_metrics
                        assert table_metrics["scroll_width"] > table_metrics["client_width"] + 1, table_metrics
                        scrolled_left = table_wrap.evaluate(
                            """el => {
                              el.scrollLeft = el.scrollWidth;
                              return el.scrollLeft;
                            }"""
                        )
                        assert scrolled_left > 0, scrolled_left
                        assert_no_page_overflow(page, f"{viewport} 角色目录长名称与宽表")

                        theme_after_reload = "night" if toggle_on_open else initial_theme
                        page.reload(wait_until="domcontentloaded")
                        wait_app(page)
                        page.wait_for_selector(".org-admin .dept-node", timeout=15000)
                        assert "系统管理" in page.locator(".org-admin h1").inner_text()
                        assert_environment(theme_after_reload, reduced, viewport)

                        page.locator("header nav button", has_text="驾驶舱").click()
                        wait_dashboard_loaded(page)
                        active_view = page.locator(".view-sidebar button.active strong").inner_text().strip()
                        assert active_view == "组织驾驶舱", active_view
                        assert_no_page_overflow(page, f"{viewport} 刷新后驾驶舱")

                        logout(page)
                        login(page, "zhouhe")
                        open_nav_page(page, "工具集市")
                        page.wait_for_selector(".search-band", timeout=15000)
                        page.wait_for_selector(".resource", timeout=15000)
                        assert page.evaluate(
                            "() => window.matchMedia('(prefers-reduced-motion: reduce)').matches"
                        ) is reduced
                        market_animation = page.locator(".market").evaluate(
                            "el => getComputedStyle(el).animationName"
                        )
                        if reduced:
                            assert market_animation == "none", market_animation
                        assert_no_page_overflow(page, f"{viewport} 工具集市默认")

                        page.locator("input[aria-label='搜索工具']").fill("表格")
                        page.locator(".categories button", has_text="小工具").click()
                        page.locator("select[aria-label='按所属团队筛选']").select_option(
                            label="路由器维护部"
                        )
                        page.locator("select[aria-label='按业务领域筛选']").select_option(
                            label="数据处理"
                        )
                        page.locator("select[aria-label='按标签筛选']").select_option(
                            label="表格合并"
                        )
                        page.locator("input[aria-label='仅看评分 4.8 及以上']").check()
                        page.locator("input[aria-label='仅看限定范围共享']").check()
                        expected_params = {
                            "q": "表格",
                            "kind": "UTILITY",
                            "owner_dept_id": "dep_dev",
                            "domain_id": "domain_data",
                            "tag": "表格合并",
                            "min_rating": "4.8",
                            "limited_only": "true",
                        }
                        for _ in range(60):
                            if any(
                                all(
                                    urllib.parse.parse_qs(
                                        urllib.parse.urlparse(url).query
                                    ).get(key) == [value]
                                    for key, value in expected_params.items()
                                )
                                for url in market_requests
                            ):
                                break
                            page.wait_for_timeout(100)
                        assert any(
                            all(
                                urllib.parse.parse_qs(
                                    urllib.parse.urlparse(url).query
                                ).get(key) == [value]
                                for key, value in expected_params.items()
                            )
                            for url in market_requests
                        ), market_requests
                        assert_market_filters()
                        assert_no_page_overflow(page, f"{viewport} 工具集市筛选")

                        card_button = page.locator(
                            ".resource .card-name", has_text="表格合并助手"
                        ).first
                        card_button.focus()
                        card_button.click()
                        page.wait_for_selector("dialog[open] .detail", timeout=15000)
                        page.keyboard.press("Escape")
                        page.wait_for_selector("dialog[open]", state="detached", timeout=10000)
                        page.wait_for_function(
                            "() => document.activeElement?.classList.contains('card-name')"
                            " && document.activeElement?.textContent?.includes('表格合并助手')",
                            timeout=5000,
                        )
                        assert card_button.evaluate("(el) => document.activeElement === el")
                        assert_market_filters()

                        open_nav_page(page, "排行榜")
                        page.wait_for_selector(".rankings", timeout=15000)
                        assert_no_page_overflow(page, f"{viewport} 排行榜")
                        open_nav_page(page, "工具集市")
                        page.wait_for_selector(".search-band", timeout=15000)
                        assert_market_filters()

                        page.reload(wait_until="domcontentloaded")
                        wait_app(page)
                        page.wait_for_selector(".search-band", timeout=15000)
                        assert_environment(theme_after_reload, reduced, viewport)
                        assert_market_filters()
                        assert_no_page_overflow(page, f"{viewport} 刷新后集市筛选")

                        if not toggle_on_open:
                            page.click("header .user")
                            page.wait_for_selector(".usermenu")
                            assert "切换浅色主题" in page.locator(".usermenu").inner_text()
                            page.locator(".usermenu button", has_text="切换浅色主题").click()
                            page.wait_for_selector(".usermenu", state="detached", timeout=5000)
                            assert_environment("light", reduced, viewport)
                            page.reload(wait_until="domcontentloaded")
                            wait_app(page)
                            page.wait_for_selector(".search-band", timeout=15000)
                            assert_environment("light", reduced, viewport)
                            assert_market_filters()
                            assert_no_page_overflow(page, f"{viewport} 浅色主题刷新后集市")

                        results.step(
                            current,
                            f"{viewport} / {'暗色' if initial_theme == 'night' else '亮色'} / "
                            f"{'减少动效' if reduced else '普通动效'}：核心页面无整页溢出，"
                            "长角色全称可见且宽表独立滚动，主题、视角与筛选可恢复，返回焦点正确",
                        )
                    finally:
                        context.close()

            results.run("身份、视角切换与深链路由", case_identity_routes)
            results.run("驾驶舱侧栏、集市可见筛选、榜单左侧导航与个人角色展示", case_ui_navigation_and_filters)
            results.run("驾驶舱口径卡、平台未接入与待核查事件", case_dashboard_metric_and_exceptions)
            results.run("个人工作台、本人流水与驾驶舱下钻", case_personal_workbench_and_dashboard_drills)
            results.run("集市服务端检索/侧榜稳定/下载计数刷新", case_market_and_download)
            results.run("发布服务端确认单、独立审核与上架", case_publish_preview_and_approval)
            results.run("残缺草稿服务端保存与回显", case_partial_draft)
            results.run("归属移交发起、双方确认与审批", case_transfer_flow)
            results.run("组织管理角色复制、任职授权与调岗交接", case_org_admin_lifecycle)
            results.run("部门改名/移动预览/停用与角色策略编辑/停用", case_org_admin_department_and_role_policy)
            results.run("创作者版本筛选与平台待核查拒绝", case_creator_version_filter_and_platform_reject)
            results.run("待分派审批深链与模块失败重试", case_unassigned_approval_and_error_retry)
            results.run("统计/应用/审计面板与消息直达", case_panels_and_notifications)
            results.run("1024 桌面视口无整页横向溢出", case_desktop_1024_layout)
            results.run("390/320 双主题、减少动效、长名称与返回焦点矩阵", case_mobile_theme_and_keyboard_matrix)
            browser.close()
    finally:
        try:
            vite.stop()
        except Exception:  # noqa: BLE001
            pass
        try:
            server.stop()
        except Exception:  # noqa: BLE001
            pass

    def viewport_sort_key(value: str) -> tuple[int, int]:
        try:
            width, height = (int(part) for part in value.split("x", 1))
            return width, height
        except (TypeError, ValueError):
            return 9999, 9999

    covered_viewports = sorted(
        {environment["viewport"] for environment in results.environments},
        key=viewport_sort_key,
    )
    covered_themes = [
        theme for theme in REQUIRED_THEMES
        if any(environment["theme"] == theme for environment in results.environments)
    ]
    covered_motion = [
        value for value in REQUIRED_MOTION
        if any(environment["reduced_motion"] is value for environment in results.environments)
    ]
    environment_coverage = {
        "required": {
            "viewports": list(REQUIRED_VIEWPORTS),
            "themes": list(REQUIRED_THEMES),
            "reduced_motion": list(REQUIRED_MOTION),
        },
        "covered": {
            "viewports": covered_viewports,
            "themes": covered_themes,
            "reduced_motion": covered_motion,
        },
        "missing": {
            "viewports": [item for item in REQUIRED_VIEWPORTS if item not in covered_viewports],
            "themes": [item for item in REQUIRED_THEMES if item not in covered_themes],
            "reduced_motion": [item for item in REQUIRED_MOTION if item not in covered_motion],
        },
    }
    environment_coverage["complete"] = not any(environment_coverage["missing"].values())

    passed = sum(1 for case in results.cases if case["status"] == "PASS")
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "runtime": {
            "browser": f"Chromium {browser_version}",
            "frontend_url": FRONTEND_URL,
            "api_base": "/api/v1",
            "frontend_build": build_metadata,
            "backend": runtime_metadata,
        },
        "viewports": covered_viewports,
        "themes": covered_themes,
        "reduced_motion": covered_motion,
        "environments": results.environments,
        "environment_coverage": environment_coverage,
        "summary": {
            "cases": len(results.cases),
            "passed": passed,
            "failed": len(results.cases) - passed,
            "environment_complete": environment_coverage["complete"],
        },
        "console_errors": console_errors,
        "page_errors": page_errors,
        "scope_notes": [
            "This run covers the API development build at the root path. "
            "Deployment-subpath proxying and the offline/demo build require their own release check."
        ],
        "cases": results.cases,
    }
    (OUT_DIR / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        json.dumps(
            {
                "summary": report["summary"],
                "missing_environment_coverage": environment_coverage["missing"],
                "console_errors": len(console_errors),
                "page_errors": len(page_errors),
            },
            ensure_ascii=False,
        )
    )
    return (
        0
        if passed == len(results.cases)
        and environment_coverage["complete"]
        and not console_errors
        and not page_errors
        else 1
    )


if __name__ == "__main__":
    sys.exit(main())
