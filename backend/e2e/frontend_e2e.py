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
import zipfile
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
    if page.locator(".usermenu").count():
        page.keyboard.press("Escape")
        page.wait_for_selector(".usermenu", state="detached", timeout=5000)
    page.click("header .user")
    page.wait_for_selector(".usermenu")
    page.get_by_role("button", name="退出登录").click()
    page.wait_for_selector("#login-username", timeout=15000)


def assert_text(page: Page, selector: str, contains: str) -> None:
    page.wait_for_selector(selector, timeout=15000)
    content = page.locator(selector).first.inner_text()
    if contains not in content:
        raise AssertionError(f"{selector} expected {contains!r}, got {content!r}")


def wait_dashboard(page: Page, title: str) -> None:
    page.wait_for_selector(".api-dashboard", timeout=15000)
    page.wait_for_function(
        "(expected) => document.querySelector('.api-dashboard h1')?.textContent.includes(expected)",
        arg=title,
        timeout=15000,
    )
    page.wait_for_function(
        "() => { const b = document.querySelector('.api-dashboard .refresh'); return Boolean(b) && !b.disabled && document.querySelectorAll('.api-dashboard .metric-card').length > 0 }",
        timeout=15000,
    )


def main() -> int:
    backend = Path(__file__).resolve().parent.parent
    root = backend.parent
    out_dir = backend / "e2e" / "frontend-real"
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    upload_fixture = out_dir / "publish-upload.zip"
    with zipfile.ZipFile(upload_fixture, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("README.md", "# Easy Hub E2E publish fixture\n")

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
                    assert "工具集市" in nav and "我的空间" in nav
                    assert "排行榜" not in nav and "审核中心" not in nav and "系统管理" not in nav
                    result.step("林岚（员工+创作者）登录：可见导航为集市/我的空间，无排行榜、审核中心/系统管理")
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
                    assert "已上传附件" in page.locator("dialog[open] .detail").inner_text()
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
                    page.wait_for_function(
                        "() => document.querySelector('dialog[open] .detail .metrics')?.innerText.includes('4.8 (5 人评分)')",
                        timeout=10000,
                    )
                    detail_after_review = page.locator("dialog[open] .detail").inner_text()
                    assert "E2E 验证评价：拓扑查询准确" in detail_after_review
                    assert "更新评价" in detail_after_review and "撤销评价" in detail_after_review
                    result.step("提交 5 星评价后即时显示 4.8 分、5 人评分、新评语和更新/撤销入口")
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
                    login(page, "zhouhe")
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
                    assert "审核中心" in nav and "组织目录" in nav and "系统管理" not in nav
                    result.step("许欣然（数据通信维护部审核员，ROOT 范围）登录：导航出现审核中心与组织目录")

                    page.locator("header nav button", has_text="组织目录").click()
                    page.wait_for_selector(".org-admin .dept-node")
                    tree_text = page.locator(".org-admin .dept-panel").inner_text()
                    assert "数据通信维护部" in tree_text and "路由器维护部" in tree_text
                    assert page.locator(".org-admin button", has_text="新增部门").count() == 0
                    result.step("审核员以组织目录只读查看范围内部部门，无新增部门入口")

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
                    assert page.locator(".org-admin button", has_text="新增部门").count() >= 1
                    page.wait_for_function(
                        "() => document.querySelector('.member-panel')?.innerText.includes('周禾')"
                    )
                    members = page.locator(".member-panel").inner_text()
                    assert "孙悦" in members and "许欣然" in members
                    result.step("周禾（维护系统部部长）仅可见本部门树与成员，但在本部门范围内拥有完整管理权限（可新增下级部门）")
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

            def f08():
                context, page = new_page(browser)
                try:
                    login(page, "linlan")
                    page.locator("header .launch").click()
                    page.wait_for_selector("dialog[open] .publication")
                    result.step("林岚点击顶栏『发布工具』打开 API 模式三步发布表单")
                    page.locator(".publication input[placeholder='如：表格合并助手']").fill("巡检报告生成助手")
                    page.locator(".publication input[placeholder='1.0.0']").fill("1.0.0")
                    page.locator(".publication textarea[placeholder='说明适合谁、能解决什么问题']").fill(
                        "根据设备巡检记录生成标准化巡检报告，支持按站点汇总。"
                    )
                    page.locator(".publication .meta-fields select").select_option("网络运维")
                    page.locator(".publication input[placeholder='用空格或逗号分隔，最多 5 个']").fill("巡检 报告 自动化")
                    page.locator(".publication footer button[type='submit']").click()
                    page.wait_for_function(
                        "() => document.querySelector('.publication .progress li[aria-current]')?.innerText.includes('接入说明')"
                    )
                    result.step("第 1 步基本信息：SKILL 类型、名称、版本、简介、领域、标签")
                    result.shot(page, "14-publish-basic")

                    page.locator(".publication .modes button", has_text="上传文件").click()
                    page.locator(".publication .upload input[type='file']").set_input_files(
                        str(upload_fixture)
                    )
                    page.wait_for_function(
                        "() => document.querySelector('.publication .upload')?.innerText.includes('publish-upload.zip')"
                    )
                    def fill_label(text: str, value: str) -> None:
                        page.locator(".publication label", has_text=text).locator("input").first.fill(value)
                    fill_label("适用环境", "Windows 11 维护终端")
                    fill_label("数据访问声明", "仅读取所选巡检记录文件")
                    fill_label("适配客户端", "任意支持 SKILL 的助手")
                    fill_label("输入示例", "一周设备巡检记录")
                    fill_label("输出示例", "标准化巡检报告")
                    page.locator(".publication textarea[placeholder='说明安装、配置和使用步骤']").fill(
                        "选择巡检记录文件，确认站点范围后生成报告并导出。"
                    )
                    result.step("第 2 步接入说明：选择附件、填写环境/数据访问/类型必填项和使用说明")
                    result.shot(page, "15-publish-source")

                    page.locator(".publication footer button[type='submit']").click()
                    page.wait_for_function(
                        "() => document.querySelector('.publication .progress li[aria-current]')?.innerText.includes('范围确认')"
                    )
                    page.locator(".publication .scopes button", has_text="指定团队").click()
                    page.locator(".publication .teams label", has_text="维护系统部").locator("input").check()
                    routing = page.locator(".publication .routing").inner_text()
                    assert "路由器维护部、维护系统部" in routing, routing
                    assert "数据通信维护部" in routing, routing
                    result.step("第 3 步范围确认：指定团队=维护系统部，可见/审核范围提示正确")
                    result.shot(page, "16-publish-confirm")

                    page.locator(".publication footer button[type='submit']").click()
                    page.wait_for_function(
                        "() => document.querySelector('.toast')?.textContent.includes('已提交审核')",
                        timeout=15000,
                    )
                    page.wait_for_function(
                        "() => document.querySelector('.workspace')?.innerText.includes('巡检报告生成助手')",
                        timeout=15000,
                    )
                    page.wait_for_selector("dialog[open]", state="detached", timeout=10000)
                    workspace_text = page.locator(".workspace").inner_text()
                    assert "待审核" in workspace_text, workspace_text[:400]
                    result.step("提交预览+提交审核成功，进入我的发布且状态为『待审核』")
                    result.shot(page, "17-publish-submitted")
                    logout(page)

                    login(page, "xuxinran")
                    page.locator("header nav button", has_text="审核中心").click()
                    page.wait_for_function(
                        "() => document.querySelector('.approvals')?.innerText.includes('巡检报告生成助手')"
                    )
                    page.locator(".approvals .record", has_text="巡检报告生成助手").first.click()
                    page.wait_for_selector(".approval-detail .detail-head h2", timeout=15000)
                    detail = page.locator(".approval-detail").inner_text()
                    assert "巡检报告生成助手" in detail and "维护系统部" in detail
                    page.locator(".approval-detail button", has_text="通过并上架").click()
                    page.wait_for_function(
                        "() => document.querySelector('.toast')?.textContent.includes('已通过并上架')",
                        timeout=15000,
                    )
                    result.step("审核员许欣然在审核中心看到并批准新发布工具")
                    logout(page)

                    login(page, "zhouhe")
                    page.locator("input[aria-label='搜索工具']").fill("巡检报告")
                    page.wait_for_function(
                        "() => [...document.querySelectorAll('.resource .card-name')].some(el => el.textContent.includes('巡检报告生成助手'))",
                        timeout=15000,
                    )
                    result.step("维护系统部（指定团队）登录后可在集市搜索到已上架工具")
                    result.shot(page, "18-published-tool-in-market")
                finally:
                    context.close()

            def f09():
                context, page = new_page(browser)
                try:
                    login(page, "linlan")
                    page.locator("header .launch").click()
                    page.wait_for_selector("dialog[open] .publication")
                    page.locator(".publication input[placeholder='如：表格合并助手']").fill("临时草稿工具")
                    page.locator(".publication textarea[placeholder='说明适合谁、能解决什么问题']").fill(
                        "验证 API 模式保存草稿到服务器"
                    )
                    page.locator(".publication .draft-btn").click()
                    page.wait_for_function(
                        "() => document.querySelector('.toast')?.textContent.includes('草稿已保存到服务器')",
                        timeout=15000,
                    )
                    result.step("新建草稿并点击『保存草稿』，服务器保存成功")
                    page.locator("dialog[open] .icon-btn.close").click()
                    page.locator("header nav button", has_text="我的空间").click()
                    page.wait_for_selector(".workspace .space-tabs")
                    page.locator(".workspace .space-tabs button", has_text="草稿箱").click()
                    page.wait_for_function(
                        "() => document.querySelector('.workspace')?.innerText.includes('临时草稿工具')",
                        timeout=15000,
                    )
                    drafts_text = page.locator(".workspace").inner_text()
                    assert "配置核查助手" in drafts_text and "站点数据清洗" in drafts_text
                    result.step("草稿箱从 /me/drafts 加载：临时草稿、配置核查助手（退回）、站点数据清洗")
                    result.shot(page, "19-workspace-drafts")

                    for draft_name in ("临时草稿工具", "站点数据清洗"):
                        row = page.locator(".workspace .record.draft", has_text=draft_name).first
                        row.locator("button[aria-label='删除草稿']").click()
                        row.locator("button", has_text="确认删除").click()
                        page.wait_for_function(
                            "() => document.querySelector('.toast')?.textContent.includes('已删除草稿')",
                            timeout=15000,
                        )
                        page.wait_for_function(
                            "(name) => !document.querySelector('.workspace')?.innerText.includes(name)",
                            arg=draft_name,
                            timeout=15000,
                        )
                    result.step("删除草稿（真实 DELETE /versions/{id} + If-Match）成功")

                    row = page.locator(".workspace .record.draft", has_text="配置核查助手").first
                    row.locator("button", has_text="继续编辑").click()
                    page.wait_for_selector("dialog[open] .publication", timeout=15000)
                    assert page.locator(".publication input[placeholder='如：表格合并助手']").input_value() == "配置核查助手"
                    notice = page.locator("dialog[open] .publication").inner_text()
                    assert "退回原因" in notice
                    result.step("从草稿箱续写被退回的『配置核查助手』，表单预填原内容与退回原因")
                    result.shot(page, "20-resume-returned-draft")

                    page.locator(".publication footer button[type='submit']").click()
                    page.wait_for_function(
                        "() => document.querySelector('.publication .progress li[aria-current]')?.innerText.includes('接入说明')"
                    )
                    access_input = page.locator(".publication label", has_text="数据访问声明").locator("input").first
                    if not access_input.input_value().strip():
                        access_input.fill("仅读取用户选中的配置片段")
                    result.shot(page, "21-returned-draft-source")
                    page.locator(".publication footer button[type='submit']").click()
                    page.wait_for_function(
                        "() => document.querySelector('.publication .progress li[aria-current]')?.innerText.includes('范围确认')"
                    )
                    page.locator(".publication footer button[type='submit']").click()
                    page.wait_for_function(
                        "() => document.querySelector('.toast')?.textContent.includes('已提交审核')",
                        timeout=15000,
                    )
                    page.wait_for_function(
                        "() => document.querySelector('.workspace')?.innerText.includes('配置核查助手')",
                        timeout=15000,
                    )
                    page.wait_for_selector("dialog[open]", state="detached", timeout=10000)
                    result.step("补齐必填声明后重新提交审核成功，我的发布显示待审核")
                    result.shot(page, "22-resubmitted")
                finally:
                    context.close()

            def f10():
                context, page = new_page(browser)
                try:
                    login(page, "linlan")
                    nav = page.locator("header nav").inner_text()
                    assert "驾驶舱" in nav
                    page.locator("header nav button", has_text="驾驶舱").click()
                    wait_dashboard(page, "个人运营驾驶舱")
                    result.step("员工林岚：导航出现驾驶舱，默认进入个人运营驾驶舱并加载真实指标")
                    result.shot(page, "23-dashboard-employee")
                    pills = page.locator(".api-dashboard .view-pills").inner_text()
                    assert "个人驾驶舱" in pills and "个人运营驾驶舱" in pills
                    page.locator(".api-dashboard .view-pills button", has_text="个人驾驶舱").click()
                    wait_dashboard(page, "个人驾驶舱")
                    page.wait_for_function(
                        "() => document.querySelector('.api-dashboard')?.innerText.includes('有效使用')"
                    )
                    result.step("切换到个人驾驶舱，展示个人指标卡、趋势、领域分布与工具使用")
                    logout(page)

                    login(page, "zhouhe")
                    nav = page.locator("header nav").inner_text()
                    assert "驾驶舱" in nav and "审核中心" in nav and "系统管理" in nav
                    page.locator("header nav button", has_text="驾驶舱").click()
                    wait_dashboard(page, "部门驾驶舱")
                    pills = page.locator(".api-dashboard .view-pills").inner_text()
                    assert "运营驾驶舱" in pills and "维护系统部及下级" in pills
                    result.step("维护系统部部长周禾：拥有驾驶舱/审核中心/系统管理入口，默认部门驾驶舱")
                    result.shot(page, "24-dashboard-minister-department")

                    page.locator(".api-dashboard .direction-switch button", has_text="内部应用").click()
                    page.wait_for_function(
                        "() => { const b = document.querySelector('.api-dashboard .refresh'); return b && !b.disabled }",
                        timeout=15000,
                    )
                    page.wait_for_function(
                        "() => document.querySelector('.api-dashboard')?.innerText.includes('应用覆盖率')"
                    )
                    page.locator(".api-dashboard .view-pills button").filter(has_text=re.compile(r"^运营驾驶舱")).click()
                    wait_dashboard(page, "运营驾驶舱")
                    page.wait_for_function(
                        "() => document.querySelector('.api-dashboard')?.innerText.includes('待办与运营动态')"
                    )
                    result.step("切换对外贡献/内部应用与运营驾驶舱（部长含运营权限）")
                    result.shot(page, "25-dashboard-minister-operations")
                    logout(page)

                    login(page, "shenjianing")
                    page.locator("header nav button", has_text="驾驶舱").click()
                    wait_dashboard(page, "组织驾驶舱")
                    page.wait_for_function(
                        "() => document.querySelector('.api-dashboard')?.innerText.includes('部门对比')"
                    )
                    compare_text = page.locator(".api-dashboard").inner_text()
                    for dept in ("路由器维护部", "维护系统部", "DCN园区维护部"):
                        assert dept in compare_text, dept
                    result.step("根部门部长沈佳宁：默认进入组织驾驶舱，查看部门对比与运营视角")
                    result.shot(page, "26-dashboard-root-organization")
                    page.locator(".api-dashboard .view-pills button").filter(has_text=re.compile(r"^运营驾驶舱")).click()
                    wait_dashboard(page, "运营驾驶舱")
                    result.step("根部门部长切换运营驾驶舱成功")
                finally:
                    context.close()

            def f11():
                context, page = new_page(browser)
                try:
                    for username, title in (
                        ("zhaomin", "平台驾驶舱"),
                        ("hechuan", "应用驾驶舱"),
                        ("xuxinran", "运营驾驶舱"),
                    ):
                        login(page, username)
                        nav = page.locator("header nav").inner_text()
                        assert "驾驶舱" in nav, username
                        page.locator("header nav button", has_text="驾驶舱").click()
                        wait_dashboard(page, title)
                        result.step(f"{username} 登录后可见驾驶舱入口并加载{title}")
                        if username == "xuxinran":
                            result.shot(page, "27-dashboard-reviewer-operations")
                        logout(page)
                finally:
                    context.close()

            def f12():
                context, page = new_page(browser)
                try:
                    login(page, "linlan")
                    employee_cards = page.locator(".resource").count()
                    logout(page)

                    login(page, "shenjianing")
                    root_cards = page.locator(".resource").count()
                    assert root_cards >= 8, f"root minister should see all listed tools, got {root_cards}"
                    assert root_cards >= employee_cards, (root_cards, employee_cards)
                    page.click("header .user")
                    page.wait_for_selector(".usermenu")
                    user_menu = page.locator(".usermenu").inner_text()
                    assert "部长" in user_menu and "数据通信维护部" in user_menu, user_menu
                    result.step(f"根部门部长看到全部已上架工具（{root_cards} 个，≥ 员工 {employee_cards} 个），个人菜单显示『数据通信维护部 · 部长』")
                    result.shot(page, "28-market-root-minister-all-tools")
                    logout(page)

                    login(page, "sunyue")
                    nav = page.locator("header nav").inner_text()
                    assert "驾驶舱" in nav
                    page.locator("header nav button", has_text="驾驶舱").click()
                    wait_dashboard(page, "个人运营驾驶舱")
                    pills = page.locator(".api-dashboard .view-pills").inner_text()
                    assert "个人运营驾驶舱" in pills and "个人驾驶舱" in pills
                    result.step("员工孙悦（发布过 t_pdf）登录后自动具备个人运营驾驶舱视角")
                    logout(page)

                    login(page, "zhouhe")
                    page.locator("header nav button", has_text="系统管理").click()
                    page.wait_for_selector(".org-admin .dept-node")
                    page.wait_for_function(
                        "() => document.querySelector('.member-panel')?.innerText.includes('周禾')"
                    )
                    member_panel = page.locator(".member-panel").inner_text()
                    assert "维护系统部部长" in member_panel, member_panel
                    assert "部长 · 维护系统部及下级" in member_panel, member_panel
                    assert "员工" in member_panel and "本人" not in member_panel, member_panel
                    result.step("部门管理成员列表展示职务与首要角色（部长 · 维护系统部及下级），不再把部长显示成『员工 本人』")
                    result.shot(page, "29-org-member-roles")
                    page.click("header .user")
                    page.wait_for_selector(".usermenu")
                    assert "部长" in page.locator(".usermenu").inner_text()
                finally:
                    context.close()

            def f13():
                context, page = new_page(browser)
                try:
                    page.goto(FRONTEND_URL + "/#tool/t_figma", wait_until="domcontentloaded")
                    page.wait_for_selector("#login-username")
                    assert "#tool/t_figma" in page.url
                    page.fill("#login-username", "linlan")
                    page.fill("#login-password", PASSWORD)
                    page.click(".login-btn")
                    wait_frontend_ready(page)
                    page.wait_for_selector("dialog[open] .detail", timeout=15000)
                    assert_text(page, "dialog[open] .detail h2", "网管拓扑 MCP")
                    result.step("未登录访问工具深链，完成登录后自动打开对应工具详情")
                    page.click("dialog[open] .close")
                    page.wait_for_function("() => !location.hash")
                    result.step("关闭详情后清理深链哈希，回到工具集市")
                finally:
                    context.close()

            result.run("FE-01", "登录页/错误密码/登录成功", f01)
            result.run("FE-02", "员工集市/详情/收藏/下载/评价/我的空间", f02)
            result.run("FE-03", "API 模式排行榜（工具/贡献者/部门）", f03)
            result.run("FE-04", "审核中心列表/详情/通过上架", f04)
            result.run("FE-05", "系统管理部门树/成员/新增子部门", f05)
            result.run("FE-06", "子部门部长部门范围隔离", f06)
            result.run("FE-07", "移动端视口与导航", f07)
            result.run("FE-08", "API 模式发布工具全流程（草稿→上传→预览→提交→审核→上架）", f08)
            result.run("FE-09", "草稿箱/删除草稿/退回稿编辑重提", f09)
            result.run("FE-10", "API 模式驾驶舱（个人运营/个人/部门/运营/组织）", f10)
            result.run("FE-11", "平台/应用/审核员角色驾驶舱入口", f11)
            result.run("FE-12", "部门树可见性/个人运营视角/成员角色显示", f12)
            result.run("FE-13", "未登录深链登录后回跳工具详情", f13)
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
