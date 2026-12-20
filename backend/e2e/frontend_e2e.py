"""Real browser E2E entry for the Vue frontend in API mode.

Starts a throwaway FastAPI backend on 127.0.0.1:8000 (fresh SQLite fixture) and
the Vite dev server (`npm run dev:api`) on 127.0.0.1:5173, then drives the real
Vue pages with Playwright (Chrome channel if available, bundled Chromium
fallback).

The maintained desktop acceptance suite lives in ``e2e.rectification_e2e`` and
is also what this compatibility entrypoint runs, so both of these commands
exercise the same up-to-date checks:

    python -m e2e.rectification_e2e
    python -m e2e.frontend_e2e
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from playwright.sync_api import Page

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


def wait_frontend_ready(page: Page) -> None:
    page.wait_for_selector(".app", timeout=20000)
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
    from .rectification_e2e import main as run_acceptance

    return run_acceptance()


if __name__ == "__main__":
    sys.exit(main())
