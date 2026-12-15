"""Real browser E2E for the Vue frontend in API mode.

Starts a throwaway FastAPI backend on 127.0.0.1:8000 (fresh SQLite fixture) and
the Vite dev server (`npm run dev:api`) on 127.0.0.1:5173, then drives the real
Vue pages with Playwright (Chrome channel if available, bundled Chromium fallback).

Usage (from backend/):
    python -m e2e.frontend_e2e
"""

from __future__ import annotations

import importlib.metadata
import json
import os
import re
import shutil
import subprocess
import sys
import time
import traceback
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

from .server import BackendServer

BACKEND_PORT = 8000
FRONTEND_PORT = 5173
FRONTEND_URL = f"http://127.0.0.1:{FRONTEND_PORT}"
PASSWORD = os.environ.get("EASYHUB_E2E_PASSWORD", "EasyHub@123")


class ViteServer:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.log_path = root / "backend" / "e2e" / "frontend-vite.log"
        self.process: subprocess.Popen | None = None
        self.log_handle = None

    def start(self) -> None:
        self.log_handle = open(self.log_path, "wb")
        env = os.environ.copy()
        env.setdefault("VITE_API_PROXY", f"http://127.0.0.1:{BACKEND_PORT}")
        npm = shutil.which("npm.cmd") or shutil.which("npm") or "npm"
        self.process = subprocess.Popen(
            [
                npm,
                "run",
                "dev:api",
                "--",
                "--host",
                "127.0.0.1",
                "--port",
                str(FRONTEND_PORT),
                "--strictPort",
            ],
            cwd=self.root,
            env=env,
            stdout=self.log_handle,
            stderr=subprocess.STDOUT,
            shell=False,
        )
        self._wait_ready()

    def _wait_ready(self, timeout: float = 60.0) -> None:
        deadline = time.time() + timeout
        last_error = ""
        while time.time() < deadline:
            if self.process is not None and self.process.poll() is not None:
                break
            try:
                with urllib.request.urlopen(FRONTEND_URL, timeout=2) as response:
                    if response.status == 200:
                        return
            except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
                last_error = str(exc)
            time.sleep(0.4)
        tail = ""
        if self.log_path.exists():
            tail = self.log_path.read_text(encoding="utf-8", errors="replace")[-3000:]
        raise RuntimeError(f"frontend dev server not ready in {timeout}s: {last_error}\n{tail}")

    def stop(self) -> None:
        if self.process is not None and self.process.poll() is None:
            pid = self.process.pid
            if os.name == "nt":
                try:
                    subprocess.run(
                        ["taskkill", "/F", "/T", "/PID", str(pid)],
                        capture_output=True,
                        check=False,
                    )
                except OSError:
                    self.process.terminate()
            else:
                self.process.terminate()
            try:
                self.process.wait(timeout=8)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=5)
        if self.log_handle is not None:
            self.log_handle.close()
            self.log_handle = None


class Result:
    def __init__(self, out_dir: Path) -> None:
        self.out_dir = out_dir
        self.cases: list[dict] = []
        self.current: dict | None = None

    def run(self, case_id: str, name: str, fn) -> None:
        self.current = {
            "id": case_id,
            "name": name,
            "status": "PASS",
            "duration_ms": 0,
            "steps": [],
            "screenshots": [],
            "error": None,
        }
        started = time.time()
        try:
            fn()
        except Exception:  # noqa: BLE001 - report exact failure with traceback
            self.current["status"] = "FAIL"
            self.current["error"] = traceback.format_exc()[-3000:]
        finally:
            self.current["duration_ms"] = int((time.time() - started) * 1000)
            self.cases.append(self.current)
            self.current = None

    def step(self, text: str) -> None:
        if self.current is not None:
            self.current["steps"].append(text)

    def shot(self, page: Page, name: str) -> None:
        target = self.out_dir / f"{name}.png"
        page.screenshot(path=str(target), full_page=False)
        if self.current is not None:
            self.current["screenshots"].append(target.name)


def wait_frontend_ready(page: Page) -> None:
    page.wait_for_selector(".search-band", timeout=20000)
    page.wait_for_selector(".api-banner", state="detached", timeout=20000)


def login(page: Page, username: str, password: str = PASSWORD) -> None:
    page.goto(FRONTEND_URL, wait_until="domcontentloaded")
    page.wait_for_selector("#login-username", timeout=15000)
    page.fill("#login-username", username)
    page.fill("#login-password", password)
    page.click(".login-btn")
    wait_frontend_ready(page)


def logout(page: Page) -> None:
    page.click("header .user")
    page.wait_for_selector(".usermenu")
    page.get_by_role("button", name="退出登录").click()
    page.wait_for_selector("#login-username", timeout=15000)


def assert_text(page: Page, selector: str, contains: str) -> None:
    page.wait_for_selector(selector, timeout=15000)
    content = page.locator(selector).first.inner_text()
    if contains not in content:
        raise AssertionError(f"{selector} expected {contains!r}, got {content!r}")


def main() -> int:
    backend = Path(__file__).resolve().parent.parent
    root = backend.parent
    out_dir = backend / "e2e" / "frontend-real"
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)

    server = BackendServer(backend, BACKEND_PORT)
    vite = ViteServer(root)
    result = Result(out_dir)
    console_errors: list[str] = []
    page_errors: list[str] = []
    request_failures: list[str] = []
    browser_version = "unknown"

    print(f"starting backend on {server.base_url} ...")
    server.start()
    print("backend ready:", server.health())
    print(f"starting frontend on {FRONTEND_URL} ...")
    vite.start()
    print("frontend ready")

    # Unauthenticated page loads probe /me (401), and FE-01 intentionally tests a wrong password (401).
    expected_statuses: set[int] = {401}

    def new_page(browser, *, mobile: bool = False):
        context = browser.new_context(
            viewport={"width": 390, "height": 844} if mobile else {"width": 1440, "height": 1000},
            locale="zh-CN",
            timezone_id="Asia/Shanghai",
            accept_downloads=True,
        )

        def on_console(message):
            if message.type != "error":
                return
            text = message.text
            if "favicon" in text.lower():
                return
            location = message.location or {}
            url = location.get("url", "") if isinstance(location, dict) else str(location)
            entry = f"{url} :: {text}"
            if re.search(r"status of (401|403|404|409|412|422)", text):
                status = int(re.search(r"status of (\d{3})", text).group(1))
                if status in expected_statuses:
                    return
            console_errors.append(entry)

        context.on("console", on_console)
        page = context.new_page()
        page.set_default_timeout(15000)
        page.set_default_navigation_timeout(20000)
        page.on("pageerror", lambda err: page_errors.append(str(err)))
        page.on(
            "requestfailed",
            lambda request: request_failures.append(f"{request.method} {request.url} {request.failure}"),
        )
        return context, page

    try:
        with sync_playwright() as playwright:
            try:
                browser = playwright.chromium.launch(channel="chrome", headless=True)
            except Exception:  # noqa: BLE001 - fallback to bundled chromium
                browser = playwright.chromium.launch(headless=True)
            browser_version = browser.version

            def f01():
                context, page = new_page(browser)
                try:
                    page.goto(FRONTEND_URL, wait_until="domcontentloaded")
                    page.wait_for_selector("#login-username")
                    result.step("打开登录页，看到账号/密码表单")
                    assert page.locator("button.login-btn").is_visible()
                    assert "数据通信维护部" in page.locator(".login-card").inner_text()
                    assert page.get_by_role("button", name=re.compile("注册")).count() == 0
                    result.step("确认无注册入口")
                    page.fill("#login-username", "shenjianing")
                    page.fill("#login-password", "wrong-password")
                    expected_statuses.add(401)
                    page.click(".login-btn")
                    page.wait_for_selector(".error", timeout=10000)
                    assert "账号或密码错误" in page.locator(".error").inner_text()
                    result.step("错误密码返回 401 并显示『账号或密码错误』")
                    result.shot(page, "01-login-error")
                    page.fill("#login-password", PASSWORD)
                    page.click(".login-btn")
                    wait_frontend_ready(page)
                    result.step("根部门部长登录成功进入工具集市")
                    result.shot(page, "02-login-success-market")
                finally:
                    context.close()

            def f02():
                context, page = new_page(browser)
                try:
                    login(page, "linlan")
                    nav = page.locator("header nav").inner_text()
                    assert "工具集市" in nav and "排行榜" in nav and "我的空间" in nav
                    assert "审核中心" not in nav and "系统管理" not in nav
                    result.step("林岚（员工+创作者）登录：可见导航为集市/排行榜/我的空间，无审核中心/系统管理")
                    result.shot(page, "03-employee-market")

                    search = page.locator("input[aria-label='搜索工具']")
                    search.fill("表格")
                    page.wait_for_function(
                        "() => [...document.querySelectorAll('.resource .card-name')].some(el => el.textContent.includes('表格合并助手'))"
                    )
                    result.step("集市搜索『表格』命中『表格合并助手』")

                    page.locator(".resource", has_text="表格合并助手").first.click()
                    page.wait_for_selector("dialog[open] .detail")
                    assert_text(page, "dialog[open] .detail h2", "表格合并助手")
                    assert "选择文件" in page.locator("dialog[open] .detail").inner_text()
                    result.step("打开详情，展示说明与接入信息")

                    download_btn = page.locator("dialog[open] .detail .tools button", has_text="下载工具")
                    with page.expect_download(timeout=15000) as download_info:
                        download_btn.click()
                    download = download_info.value
                    assert download.suggested_filename.endswith(".zip"), download.suggested_filename
                    saved_path = out_dir / "downloaded-artifact.zip"
                    download.save_as(str(saved_path))
                    assert saved_path.stat().st_size > 0
                    result.step(f"真实下载附件成功：{download.suggested_filename}（{saved_path.stat().st_size} 字节）")
                    page.click("dialog[open] .close")

                    # Favorite + review a tool authored by another department member.
                    page.locator("input[aria-label='搜索工具']").fill("网管拓扑")
                    page.wait_for_function(
                        "() => [...document.querySelectorAll('.resource .card-name')].some(el => el.textContent.includes('网管拓扑 MCP'))"
                    )
                    page.locator(".resource", has_text="网管拓扑 MCP").first.click()
                    page.wait_for_selector("dialog[open] .detail")
                    assert_text(page, "dialog[open] .detail h2", "网管拓扑 MCP")
                    page.wait_for_function(
                        "() => document.querySelector('dialog[open] .detail')?.innerText.includes('在 MCP 客户端中添加网管服务')"
                    )
                    fav = page.locator("dialog[open] .detail .tools button", has_text="收藏")
                    if fav.count():
                        fav.first.click()
                    page.wait_for_function(
                        "() => [...document.querySelectorAll('dialog[open] .detail .tools button')].some(b => b.textContent.includes('已收藏'))"
                    )
                    result.step("收藏同事发布工具，按钮状态变为『已收藏』")
                    result.shot(page, "04-tool-detail-favorited")

                    page.locator("dialog[open] .detail .tabs button", has_text="评价").click()
                    page.locator("dialog[open] .detail .rate button[aria-label='5 星']").click()
                    page.locator("dialog[open] .detail textarea").fill("E2E 验证评价：拓扑查询准确")
                    page.locator("dialog[open] .detail form .primary").click()
                    page.wait_for_function(
                        "() => document.querySelector('.toast')?.textContent.includes('评价已保存')",
                        timeout=10000,
                    )
                    result.step("提交 5 星评价并保存成功")
                    page.click("dialog[open] .close")

                    # Reload keeps session and favorite state from the backend.
                    page.reload(wait_until="domcontentloaded")
                    wait_frontend_ready(page)
                    assert page.locator("header nav").is_visible()
                    result.step("刷新页面后会话保持，仍停留在 API 模式")

                    # Workspace tabs show my review.
                    page.locator("header nav button", has_text="我的空间").click()
                    page.wait_for_selector(".workspace .space-tabs")
                    page.locator(".workspace .space-tabs button", has_text="我的评价").click()
                    page.wait_for_function(
                        "() => document.querySelector('.workspace')?.innerText.includes('网管拓扑 MCP')"
                    )
                    result.step("我的空间 → 我的评价列表出现『网管拓扑 MCP』")
                    result.shot(page, "05-workspace-my-reviews")
                finally:
                    context.close()

            def f03():
                context, page = new_page(browser)
                try:
                    login(page, "linlan")
                    page.locator("header nav button", has_text="排行榜").click()
                    page.wait_for_selector(".rankings")
                    page.wait_for_selector(".rankings .record", timeout=15000)
                    assert "工具榜" in page.locator(".rankings .tabs").inner_text()
                    result.step("打开 API 模式排行榜，工具榜加载真实数据")

                    page.locator(".rankings .tabs button", has_text="贡献者榜").click()
                    page.wait_for_function(
                        "() => document.querySelectorAll('.rankings .record').length > 0"
                    )
                    result.step("切换贡献者榜，出现贡献者排行")
                    result.shot(page, "06-rankings-tools-or-person")

                    page.locator(".rankings .tabs button", has_text="部门榜").click()
                    page.wait_for_selector(".rankings .toolbar select[aria-label='排行指标']")
                    page.select_option(".rankings .toolbar select[aria-label='排行指标']", "coverage")
                    page.wait_for_function(
                        "() => document.querySelectorAll('.rankings .record').length > 0"
                    )
                    body = page.locator(".rankings").inner_text()
                    assert "维护系统部" in body or "路由器维护部" in body or "DCN园区维护部" in body
                    result.step("切换部门榜 + 有效使用覆盖率指标，展示部门数据/低样本隐藏状态")
                    result.shot(page, "07-rankings-departments")
                finally:
                    context.close()

            def f04():
                context, page = new_page(browser)
                try:
                    login(page, "xuxinran")
                    nav = page.locator("header nav").inner_text()
                    assert "审核中心" in nav and "系统管理" in nav
                    result.step("许欣然（数据通信维护部审核员，ROOT 范围）登录：导航出现审核中心与系统管理")

                    page.locator("header nav button", has_text="审核中心").click()
                    page.wait_for_selector(".approvals")
                    page.wait_for_function(
                        "() => document.querySelector('.approvals')?.innerText.includes('报表自动推送')"
                    )
                    result.step("审核中心出现待审任务『报表自动推送』")
                    page.locator(".approvals .record", has_text="报表自动推送").first.click()
                    page.wait_for_selector(".approval-detail .detail-head h2", timeout=15000)
                    detail_text = page.locator(".approval-detail").inner_text()
                    assert "报表自动推送" in detail_text, detail_text[:300]
                    assert "可见范围" in detail_text, detail_text[:300]
                    result.step("打开审批详情，展示申报、来源与受众范围")
                    result.shot(page, "08-approval-detail")

                    page.locator(".approval-detail button", has_text="通过并上架").click()
                    page.wait_for_selector(".toast", timeout=10000)
                    assert "已通过并上架" in page.locator(".toast").inner_text()
                    page.wait_for_function(
                        "() => document.querySelector('.approvals')?.innerText.includes('没有待你审核的发布')"
                    )
                    result.step("点击『通过并上架』成功，待审列表清空")

                    # Approved public tool is now listed in the reviewer's own department market.
                    page.locator("header nav button", has_text="工具集市").click()
                    wait_frontend_ready(page)
                    page.locator("input[aria-label='搜索工具']").fill("报表自动推送")
                    page.wait_for_function(
                        "() => [...document.querySelectorAll('.resource .card-name')].some(el => el.textContent.includes('报表自动推送'))"
                    )
                    result.step("通过后工具进入集市，搜索『报表自动推送』可见")
                    result.shot(page, "09-approved-tool-in-market")
                finally:
                    context.close()

            def f05():
                context, page = new_page(browser)
                try:
                    login(page, "shenjianing")
                    page.locator("header nav button", has_text="系统管理").click()
                    page.wait_for_selector(".org-admin")
                    page.wait_for_function(
                        "() => document.querySelectorAll('.org-admin .dept-node').length >= 4"
                    )
                    tree_text = page.locator(".org-admin .dept-panel").inner_text()
                    for name in ("数据通信维护部", "路由器维护部", "维护系统部", "DCN园区维护部"):
                        assert name in tree_text, f"missing department {name}"
                    result.step("系统管理展示部门树：数据通信维护部 → 路由器维护部 / 维护系统部 / DCN园区维护部")

                    page.locator(".dept-node", has_text="路由器维护部").click()
                    page.wait_for_function(
                        "() => document.querySelector('.member-panel')?.innerText.includes('梁晨')"
                    )
                    panel = page.locator(".member-panel").inner_text()
                    assert "林岚" in panel and "陈子航" in panel and "何川" in panel
                    result.step("点击路由器维护部，显示真实成员与角色任职")
                    result.shot(page, "10-org-tree-members")

                    page.locator(".org-admin button", has_text="新增部门").click()
                    page.wait_for_selector(".add-form")
                    page.select_option(".add-form select", "dep_root")
                    inputs = page.locator(".add-form input")
                    inputs.nth(0).fill("核心网维护部")
                    inputs.nth(1).fill("CORE")
                    page.locator(".add-form button", has_text="保存").click()
                    page.wait_for_selector(".toast", timeout=10000)
                    assert "核心网维护部" in page.locator(".toast").inner_text()
                    page.wait_for_function(
                        "() => document.querySelector('.org-admin .dept-panel')?.innerText.includes('核心网维护部')"
                    )
                    page.locator(".dept-node", has_text="核心网维护部").click()
                    page.wait_for_function(
                        "() => document.querySelector('.member-panel')?.innerText.includes('该部门暂无直接成员')"
                    )
                    result.step("新增子部门『核心网维护部』成功，树节点出现且成员为空")
                    result.shot(page, "11-org-department-created")
                finally:
                    context.close()

            def f06():
                context, page = new_page(browser)
                try:
                    login(page, "zhouhe")
                    page.locator("header nav button", has_text="系统管理").click()
                    page.wait_for_selector(".org-admin .dept-node")
                    tree_text = page.locator(".org-admin .dept-panel").inner_text()
                    assert "维护系统部" in tree_text
                    assert "路由器维护部" not in tree_text and "DCN园区维护部" not in tree_text
                    assert page.locator(".org-admin button", has_text="新增部门").count() == 0
                    page.wait_for_function(
                        "() => document.querySelector('.member-panel')?.innerText.includes('周禾')"
                    )
                    members = page.locator(".member-panel").inner_text()
                    assert "孙悦" in members and "许欣然" in members
                    result.step("周禾（维护系统部部长）仅可见本部门树与成员，无新增部门入口")
                    result.shot(page, "12-lead-scoped-org")
                finally:
                    context.close()

            def f07():
                context, page = new_page(browser, mobile=True)
                try:
                    login(page, "wangbowen")
                    overflow = page.evaluate(
                        "() => document.documentElement.scrollWidth - window.innerWidth"
                    )
                    assert overflow <= 1, f"mobile horizontal overflow {overflow}px"
                    result.step("移动端 390x844：DCN园区维护部部长登录，集市无横向溢出")
                    result.shot(page, "13-mobile-market")
                    page.locator("header nav button", has_text="排行榜").click()
                    page.wait_for_selector(".rankings")
                    result.step("移动端可进入排行榜页面")
                finally:
                    context.close()

            result.run("FE-01", "登录页/错误密码/登录成功", f01)
            result.run("FE-02", "员工集市/详情/收藏/下载/评价/我的空间", f02)
            result.run("FE-03", "API 模式排行榜（工具/贡献者/部门）", f03)
            result.run("FE-04", "审核中心列表/详情/通过上架", f04)
            result.run("FE-05", "系统管理部门树/成员/新增子部门", f05)
            result.run("FE-06", "子部门部长部门范围隔离", f06)
            result.run("FE-07", "移动端视口与导航", f07)
            browser.close()
    finally:
        vite.stop()
        server.stop()

    passed = sum(1 for case in result.cases if case["status"] == "PASS")
    failed = len(result.cases) - passed
    payload = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "frontend_url": FRONTEND_URL,
        "backend_url": server.base_url,
        "browser": browser_version,
        "playwright": importlib.metadata.version("playwright"),
        "summary": {
            "cases": len(result.cases),
            "passed": passed,
            "failed": failed,
            "steps": sum(len(case["steps"]) for case in result.cases),
        },
        "console_errors": console_errors,
        "page_errors": page_errors,
        "request_failures": request_failures,
        "cases": result.cases,
    }
    (out_dir / "report.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    lines = [
        "# Easy Hub 前端真实 Playwright E2E 报告",
        "",
        f"- 时间：{payload['generated_at']}",
        f"- 浏览器：{browser_version} · Playwright {payload['playwright']}",
        f"- 地址：{FRONTEND_URL}（Vite API 模式）→ {server.base_url}（FastAPI + SQLite 夹具）",
        f"- 结果：**{passed}/{len(result.cases)} 通过**，{payload['summary']['steps']} 个验证步骤",
        f"- 控制台错误：{len(console_errors)}，页面错误：{len(page_errors)}，请求失败：{len(request_failures)}",
        "",
        "| 用例 | 名称 | 结果 | 耗时 | 截图 |",
        "|---|---|---|---|---|",
    ]
    for case in result.cases:
        shots = " ".join(f"[{name}](frontend-real/{name})" for name in case["screenshots"]) or "—"
        lines.append(
            f"| {case['id']} | {case['name']} | {case['status']} | {case['duration_ms']} ms | {shots} |"
        )
        if case["error"]:
            lines.append(f"\n> 失败原因：{case['error']}\n")
    if console_errors:
        lines += ["", "## 控制台错误", ""] + [f"- {item}" for item in console_errors]
    (backend / "e2e" / "frontend_real_report.md").write_text(
        "\n".join(lines) + "\n", encoding="utf-8"
    )

    print(
        json.dumps(
            {
                "summary": payload["summary"],
                "console_errors": len(console_errors),
                "page_errors": len(page_errors),
                "request_failures": len(request_failures),
                "report": str(backend / "e2e" / "frontend_real_report.md"),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    for case in result.cases:
        print(f"[{case['status']}] {case['id']} {case['name']} ({case['duration_ms']} ms)")
        if case["error"]:
            print("   ", case["error"].splitlines()[0])
    return 0 if failed == 0 and not console_errors and not page_errors else 1


if __name__ == "__main__":
    sys.exit(main())
