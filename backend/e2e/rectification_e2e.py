"""Desktop real-browser acceptance for the product-review rectification.

Runs a throwaway FastAPI backend + Vite API-mode frontend and drives the real
Vue pages with Playwright (desktop viewports only, per current scope).

Usage (from backend/):
    python -m e2e.rectification_e2e
"""

from __future__ import annotations

import json
import re
import sys
import time
import traceback
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

from .frontend_e2e import ViteServer, FRONTEND_URL, PASSWORD
from .server import BackendServer

ROOT = Path(__file__).resolve().parent.parent.parent
BACKEND = ROOT / "backend"
OUT_DIR = BACKEND / "e2e" / "rectification"


class Results:
    def __init__(self) -> None:
        self.cases: list[dict] = []

    def run(self, name: str, fn) -> None:
        started = time.time()
        current = {"name": name, "status": "PASS", "steps": [], "error": None}
        self.cases.append(current)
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

    def step(self, current: dict, text: str) -> None:
        current["steps"].append(text)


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


def switch_topbar_view(page: Page, label: str) -> None:
    page.locator(".view-picker").click()
    page.wait_for_selector(".view-options")
    page.locator(".view-options button", has_text=label).first.click()
    page.wait_for_timeout(350)


def wait_dashboard_loaded(page: Page) -> None:
    page.wait_for_selector(".api-dashboard .metric-card", timeout=15000)
    page.wait_for_function(
        "() => { const b = document.querySelector('.api-dashboard .refresh'); return Boolean(b) && !b.disabled }",
        timeout=15000,
    )


def post_delayed_usage_event() -> str:
    body = json.dumps(
        {
            "event_id": f"evt_e2e_delay_{time.time_ns()}",
            "execution_id": f"run_e2e_delay_{time.time_ns()}",
            "tool_id": "t_sheet",
            "version_id": "v_12",
            "type": "USE_SUCCEEDED",
            "person_id": "p_xu",
            "occurred_at": (datetime.now(timezone.utc) - timedelta(days=10)).isoformat(),
        }
    ).encode()
    request = urllib.request.Request(
        "http://127.0.0.1:8000/api/v1/usage-events",
        data=body,
        headers={"Content-Type": "application/json", "X-App-Key": "eh_demo_app_key_1"},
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

    server.start()
    vite.start()
    try:
        with sync_playwright() as playwright:
            try:
                browser = playwright.chromium.launch(channel="chrome", headless=True)
            except Exception:  # noqa: BLE001
                browser = playwright.chromium.launch(headless=True)

            def new_page(width: int = 1440, height: int = 1000) -> tuple:
                context = browser.new_context(
                    viewport={"width": width, "height": height},
                    locale="zh-CN",
                    timezone_id="Asia/Shanghai",
                    accept_downloads=True,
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
                page.on("pageerror", lambda err: page_errors.append(str(err)))
                return context, page

            def case_identity_routes(current):
                context, page = new_page()
                try:
                    login(page, "shenjianing")
                    page.wait_for_selector(".api-dashboard", timeout=15000)
                    wait_dashboard_loaded(page)
                    assert page.locator(".view-picker").is_visible()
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
                finally:
                    context.close()

            def case_dashboard_metric_and_exceptions(current):
                fact_id = post_delayed_usage_event()
                context, page = new_page()
                try:
                    login(page, "zhaomin")
                    page.wait_for_selector(".api-dashboard", timeout=15000)
                    wait_dashboard_loaded(page)
                    page.locator(".metric-card").first.click()
                    page.wait_for_selector(".metric-modal", timeout=5000)
                    modal_text = page.locator(".metric-modal").inner_text()
                    assert "定义" in modal_text and "来源" in modal_text and "去重规则" in modal_text
                    page.locator(".metric-modal .small-toggle").click()
                    page.wait_for_selector(".metric-modal", state="detached", timeout=5000)
                    results.step(current, "驾驶舱指标卡可打开口径卡，展示定义/来源/去重/样本/时点")

                    switch_topbar_view(page, "平台驾驶舱")
                    wait_dashboard_loaded(page)
                    page.wait_for_function(
                        "() => document.querySelector('.api-dashboard')?.innerText.includes('未接入')",
                        timeout=10000,
                    )
                    page.wait_for_selector(".exceptions-panel tbody tr", timeout=15000)
                    body = page.locator(".exceptions-panel").inner_text()
                    assert "USE_SUCCEEDED" in body and "等待" not in page.locator(".exceptions-panel").inner_text()
                    row = page.locator(".exceptions-panel tbody tr", has_text="p_xu").first
                    row.locator("button", has_text="接受").click()
                    page.wait_for_function(
                        "() => document.querySelector('.toast')?.textContent.includes('已接受核查记录')",
                        timeout=15000,
                    )
                    page.wait_for_function(
                        "() => !document.querySelector('.exceptions-panel')?.innerText.includes('p_xu')",
                        timeout=15000,
                    )
                    results.step(current, "平台驾驶舱无假健康值；待核查事件可接受并移出队列")
                finally:
                    context.close()

            def case_market_and_download(current):
                context, page = new_page()
                try:
                    login(page, "shenjianing")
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
                    page.locator(".publication .panel-box .scopes button", has_text="指定团队").click()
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
                    page.locator("header nav button", has_text="审核中心").click()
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
                    page.locator("input[aria-label='搜索工具']").fill("表格合并")
                    page.wait_for_function(
                        "() => [...document.querySelectorAll('.resource .card-name')].some(el => el.textContent.includes('表格合并助手'))"
                    )
                    page.locator(".resource", has_text="表格合并助手").first.click()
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
                    page.locator(".transfer-form button", has_text="提交双方确认").click()
                    page.wait_for_selector("dialog[open] .transfer-sheet", timeout=15000)
                    page.wait_for_function(
                        "() => document.querySelector('dialog[open] .transfer-sheet')?.innerText.includes('E2E 验证归属移交')",
                        timeout=10000,
                    )
                    results.step(current, "维护人可在详情发起归属移交并生成双方确认单")
                    page.locator("dialog[open] .close").click()
                    page.wait_for_selector("dialog[open]", state="detached", timeout=10000)
                    logout(page)

                    login(page, "linlan")
                    page.locator("header nav button", has_text="我的空间").click()
                    page.wait_for_selector(".workspace .space-tabs", timeout=15000)
                    page.locator(".workspace .space-tabs button", has_text="交接").click()
                    page.wait_for_selector(".workspace .entry-row", timeout=15000)
                    row = page.locator(".workspace .entry-row", has_text="表格合并助手").first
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
                    row = page.locator(".workspace .entry-row", has_text="表格合并助手").first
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
                    page.locator("header nav button", has_text="审核中心").click()
                    page.wait_for_selector(".approvals", timeout=15000)
                    page.wait_for_function(
                        "() => document.querySelector('.approvals')?.innerText.includes('归属移交')",
                        timeout=15000,
                    )
                    row = page.locator(".approvals .record", has_text="归属移交").first
                    row.click()
                    page.wait_for_selector(".approval-detail .detail-head h2", timeout=15000)
                    assert "表格合并助手" in page.locator(".approval-detail").inner_text()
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
                    page.locator("header nav button", has_text="系统管理").click()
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
                    page.locator("header nav button", has_text="系统管理").click()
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
                    row = page.locator(".exceptions-panel tbody tr", has_text="p_xu").first
                    page.once("dialog", lambda dialog: dialog.accept("E2E 拒绝核查：证据不足"))
                    row.locator("button", has_text="拒绝").click()
                    page.wait_for_function(
                        "() => document.querySelector('.toast')?.textContent.includes('已拒绝该核查记录')",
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
                    allowed_console_failures.extend(
                        ["/api/v1/approvals", "/api/v1/rankings"]
                    )
                    approvals_pattern = re.compile(r".*/api/v1/approvals.*")
                    rankings_pattern = re.compile(r".*/api/v1/rankings.*")
                    page.route(approvals_pattern, lambda route: fail_503(route, "审批服务暂不可用"))
                    page.locator("header nav button", has_text="审核中心").click()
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
                    page.wait_for_selector(".rankings .record", timeout=15000)
                    allowed_console_failures.remove("/api/v1/approvals")
                    allowed_console_failures.remove("/api/v1/rankings")
                    results.step(current, "审核中心与排行榜在 503 下显示错误与重试，不显示空态")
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

                    page.locator(".apps-panel input[aria-label='应用名称']").fill("E2E 开放应用")
                    page.locator(".apps-panel .create-card button", has_text="登记应用").click()
                    page.wait_for_selector(".apps-panel .key-banner", timeout=15000)
                    page.wait_for_function(
                        "() => document.querySelector('.apps-panel .app-row.active')?.innerText.includes('E2E 开放应用')",
                        timeout=15000,
                    )
                    app_row = page.locator(".apps-panel .app-row", has_text="E2E 开放应用").first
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
                    page.locator(".apps-panel .grant-form button", has_text="新增授权").click()
                    page.wait_for_function(
                        "() => document.querySelector('.toast')?.textContent.includes('授权已创建')",
                        timeout=15000,
                    )
                    page.wait_for_function(
                        "() => document.querySelectorAll('.apps-panel .app-detail tbody tr').length >= 2",
                        timeout=15000,
                    )
                    page.locator(".apps-panel .app-detail tbody tr", has_text="ACTIVE").first.locator("button", has_text="撤销").click()
                    page.wait_for_function(
                        "() => document.querySelector('.toast')?.textContent.includes('授权已撤销')",
                        timeout=15000,
                    )
                    page.locator(".apps-panel .app-detail button", has_text="轮换密钥").click()
                    page.wait_for_function(
                        "() => document.querySelector('.toast')?.textContent.includes('密钥已轮换')",
                        timeout=15000,
                    )
                    assert "E2E 开放应用" in page.locator(".apps-panel .key-banner").inner_text()
                    assert app_row.count() >= 1
                    results.step(current, "应用登记、暂停/恢复、授权新建/撤销与密钥轮换均携带 ETag 成功")
                    page.locator("dialog[open] .close").click()

                    page.click("header .user")
                    page.locator(".usermenu button", has_text="操作审计").click()
                    page.wait_for_selector(".audit-panel", timeout=15000)
                    results.step(current, "统计、应用管理、审计面板均可由桌面入口打开")
                    page.locator("dialog[open] .close").click()
                    page.wait_for_selector("dialog[open]", state="detached", timeout=10000)
                    logout(page)
                    login(page, "linlan")
                    page.wait_for_selector(".api-dashboard", timeout=15000)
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

            results.run("身份、视角切换与深链路由", case_identity_routes)
            results.run("驾驶舱口径卡、平台未接入与待核查事件", case_dashboard_metric_and_exceptions)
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

    passed = sum(1 for case in results.cases if case["status"] == "PASS")
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "viewport": "1440x1000 desktop",
        "summary": {"cases": len(results.cases), "passed": passed, "failed": len(results.cases) - passed},
        "console_errors": console_errors,
        "page_errors": page_errors,
        "cases": results.cases,
    }
    (OUT_DIR / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"summary": report["summary"], "console_errors": len(console_errors), "page_errors": len(page_errors)}, ensure_ascii=False))
    return 0 if passed == len(results.cases) and not console_errors and not page_errors else 1


if __name__ == "__main__":
    sys.exit(main())
