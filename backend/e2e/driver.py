"""Swagger UI driver and test recorder for the Playwright acceptance run."""

from __future__ import annotations

import hashlib
import json
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from playwright.sync_api import Page, Response, TimeoutError as PlaywrightTimeoutError


@dataclass
class StepRecord:
    label: str
    method: str
    path: str
    status: int | None
    expected: int
    ok: bool
    duration_ms: int
    request: str
    response: str
    error: str | None = None
    download: dict | None = None

    def to_dict(self) -> dict:
        return {
            "label": self.label,
            "method": self.method,
            "path": self.path,
            "status": self.status,
            "expected_status": self.expected,
            "ok": self.ok,
            "duration_ms": self.duration_ms,
            "request": self.request,
            "response": self.response,
            "error": self.error,
            "download": self.download,
        }


@dataclass
class CaseRecord:
    id: str
    capability: str
    name: str
    expected: str
    started_at: datetime = field(default_factory=datetime.now)
    duration_ms: int = 0
    status: str = "PASS"
    error: str | None = None
    steps: list[StepRecord] = field(default_factory=list)
    screenshot: str | None = None
    failure_screenshot: str | None = None

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "capability": self.capability,
            "name": self.name,
            "expected": self.expected,
            "status": self.status,
            "error": self.error,
            "started_at": self.started_at.isoformat(timespec="seconds"),
            "duration_ms": self.duration_ms,
            "screenshot": self.screenshot,
            "failure_screenshot": self.failure_screenshot,
            "steps": [step.to_dict() for step in self.steps],
        }


@dataclass
class OpResult:
    method: str
    path: str
    status: int
    text: str
    data: Any
    headers: dict
    download: dict | None = None


class Recorder:
    def __init__(self, out_dir: Path) -> None:
        self.out_dir = out_dir
        self.cases: list[CaseRecord] = []
        self.current: CaseRecord | None = None
        self.console_errors: list[str] = []
        self.expected_console: list[str] = []
        self.page_errors: list[str] = []
        self.request_failures: list[str] = []
        self.started_at = datetime.now()

    def case(self, case_id: str, capability: str, name: str, expected: str):
        recorder = self

        class _CaseContext:
            def __enter__(self) -> CaseRecord:
                record = CaseRecord(
                    id=case_id, capability=capability, name=name, expected=expected
                )
                recorder.current = record
                return record

            def __exit__(self, exc_type, exc, tb) -> bool:
                record = recorder.current
                assert record is not None
                record.duration_ms = int(
                    (datetime.now() - record.started_at).total_seconds() * 1000
                )
                if exc is not None:
                    record.status = "FAIL"
                    record.error = str(exc)[:2000]
                recorder.cases.append(record)
                recorder.current = None
                return False

        return _CaseContext()

    def elapsed_seconds(self) -> float:
        return (datetime.now() - self.started_at).total_seconds()


class SwaggerDriver:
    """A tiny operator for Swagger UI's real interactive forms."""

    def __init__(
        self,
        page: Page,
        base_url: str,
        recorder: Recorder,
        download_dir: Path,
    ) -> None:
        self.page = page
        self.base_url = base_url.rstrip("/")
        self.recorder = recorder
        self.download_dir = download_dir
        self.operations: dict[tuple[str, str], str] = {}
        self.state: dict[str, Any] = {
            "assignment": None,
            "if_match": None,
            "app_key": None,
            "inject_idempotency": True,
        }
        self.context: dict[str, Any] = {}
        self.last_block = None
        self.person: str | None = None
        self.clicked_operations: set[tuple[str, str]] = set()
        self.login_count = 0

    # --- setup ---------------------------------------------------------

    def attach_routes(self) -> None:
        def handler(route):
            request = route.request
            path = request.url.split("?")[0]
            headers = {
                key: value
                for key, value in request.headers.items()
                if key.lower()
                not in {"idempotency-key", "x-assignment-id", "if-match", "x-app-key"}
            }
            if path.endswith("/api/v1/usage-events"):
                if self.state.get("app_key"):
                    headers["X-App-Key"] = self.state["app_key"]
            else:
                if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
                    if self.state.get("inject_idempotency", True):
                        headers["Idempotency-Key"] = (
                            self.state.get("fixed_idempotency_key") or str(uuid.uuid4())
                        )
                if self.state.get("assignment"):
                    headers["X-Assignment-Id"] = self.state["assignment"]
                if self.state.get("if_match") and request.method in {
                    "POST",
                    "PUT",
                    "PATCH",
                    "DELETE",
                }:
                    headers["If-Match"] = self.state["if_match"]
            route.continue_(headers=headers)

        self.page.route("**/api/v1/**", handler)

    def load(self) -> None:
        self.reload_ui()
        self.page.screenshot(
            path=str(self.recorder.out_dir / "screenshots" / "00-swagger-ui.png")
        )

    def reload_ui(self) -> None:
        """Reload Swagger so every case starts with clean forms.

        Swagger keeps query values between executions; without a reload a
        search from one case leaks into the next. Reloading also keeps the DOM
        small, which matters with 76 operations and large JSON responses.
        """
        self.page.goto(f"{self.base_url}/docs", wait_until="domcontentloaded")
        self.page.wait_for_selector("div.opblock", timeout=30000)
        self.operations = {
            (item["method"], item["path"]): item["id"]
            for item in self.page.evaluate(
                """() => [...document.querySelectorAll('div.opblock')].map(b => ({
                    id: b.id,
                    method: b.querySelector('.opblock-summary-method').innerText,
                    path: b.querySelector('.opblock-summary-path').getAttribute('data-path'),
                }))"""
            )
        }
        self.last_block = None

    # --- UI mechanics ---------------------------------------------------

    def block(self, method: str, path: str):
        operation_id = self.operations.get((method, path))
        if operation_id is None:
            raise AssertionError(f"Swagger 中找不到 {method} {path}")
        return self.page.locator("#" + operation_id)

    def open_operation(self, method: str, path: str):
        block = self.block(method, path)
        block.scroll_into_view_if_needed(timeout=8000)
        summary = block.locator("button.opblock-summary-control")
        if summary.get_attribute("aria-expanded") != "true":
            summary.click(timeout=8000)
            self.page.wait_for_timeout(150)
        try:
            block.locator(".opblock-body").wait_for(state="visible", timeout=4000)
        except PlaywrightTimeoutError:
            pass
        try_button = block.locator("button.try-out__btn")
        if try_button.count():
            first_button = try_button.first
            if "try it out" in (first_button.inner_text() or "").lower():
                first_button.click(timeout=8000)
                self.page.wait_for_timeout(150)
        self.last_block = block
        self.clicked_operations.add((method, path))
        return block

    def _set_param(self, block, name: str, value: Any) -> None:
        row = block.locator(f'tr[data-param-name="{name}"]')
        if row.count() == 0:
            raise AssertionError(f"操作表单缺少参数 {name}")
        select = row.locator("select")
        if select.count():
            select.first.select_option(str(value).lower() if isinstance(value, bool) else str(value))
            return
        input_box = row.locator("input")
        if input_box.count() == 0:
            raise AssertionError(f"参数 {name} 没有可填写的输入框")
        input_box.first.fill(str(value))

    def _set_body(self, block, body: Any) -> None:
        textarea = block.locator("textarea.body-param__text")
        if textarea.count() == 0:
            raise AssertionError("该操作没有请求体输入框")
        text = body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)
        textarea.first.fill(text)

    def _set_files(self, block, files: str | list[str]) -> None:
        file_input = block.locator('input[type="file"]')
        if file_input.count() == 0:
            raise AssertionError("该操作没有文件上传控件")
        file_input.first.set_input_files(files)

    # --- operations -----------------------------------------------------

    def login(self, person_id: str) -> OpResult:
        result = self.execute(
            "POST",
            "/api/v1/auth/dev-login",
            expected=200,
            body={"person_id": person_id},
            label=f"登录 {person_id}",
        )
        assert result.data["person"]["id"] == person_id, result.text
        self.person = person_id
        self.login_count += 1
        return result

    def logout(self) -> OpResult:
        result = self.execute(
            "POST", "/api/v1/auth/logout", expected=204, label="退出登录"
        )
        self.person = None
        return result

    def execute(
        self,
        method: str,
        path: str,
        *,
        expected: int = 200,
        params: dict[str, Any] | None = None,
        body: Any = None,
        files: str | list[str] | None = None,
        label: str | None = None,
        download: bool = False,
        download_name: str = "download.bin",
        timeout: int = 15000,
    ) -> OpResult:
        case = self.recorder.current
        assert case is not None, "execute() 必须在 case() 内调用"
        started = time.perf_counter()
        step_label = label or f"{method} {path}"
        print(f"    -> {step_label}", flush=True)
        resolved = path
        block = None
        status: int | None = None
        text = ""
        parsed: Any = None
        headers: dict = {}
        download_info: dict | None = None
        error: str | None = None
        try:
            block = self.open_operation(method, path)
            for name, value in (params or {}).items():
                self._set_param(block, name, value)
                resolved = resolved.replace("{" + name + "}", str(value))
            if body is not None:
                self._set_body(block, body)
            elif block.locator("textarea.body-param__text").count():
                # Clear Swagger's example body for optional-body operations.
                block.locator("textarea.body-param__text").first.fill("{}")
            if files is not None:
                self._set_files(block, files)
            path_part = unquote(resolved)

            def matches(response: Response) -> bool:
                url = unquote(response.url).split("?")[0]
                return response.request.method == method and path_part in url

            with self.page.expect_response(matches, timeout=timeout) as info:
                block.get_by_role("button", name="Execute").click(timeout=8000)
            response = info.value
            status = response.status
            headers = dict(response.headers)
            try:
                text = response.text()
            except Exception:  # noqa: BLE001 - binary responses
                text = ""
            try:
                parsed = json.loads(text) if text else None
            except json.JSONDecodeError:
                parsed = None
            if download:
                target = self.download_dir / download_name
                target.parent.mkdir(parents=True, exist_ok=True)
                with self.page.expect_download(timeout=12000) as download_info_ctx:
                    block.get_by_role("link", name="Download file").click(timeout=8000)
                download_obj = download_info_ctx.value
                download_obj.save_as(target)
                payload = target.read_bytes()
                download_info = {
                    "filename": download_obj.suggested_filename,
                    "saved_as": str(target.relative_to(self.recorder.out_dir)),
                    "size_bytes": len(payload),
                    "sha256": hashlib.sha256(payload).hexdigest(),
                }
                text = json.dumps(download_info, ensure_ascii=False)
                parsed = download_info
            self.page.wait_for_timeout(250)
            if status != expected:
                error = f"期望 HTTP {expected}，实际 {status}"
                raise AssertionError(f"{step_label}: {error} :: {text[:400]}")
            return OpResult(
                method=method,
                path=resolved,
                status=status,
                text=text,
                data=parsed,
                headers=headers,
                download=download_info,
            )
        except Exception as exc:  # noqa: BLE001 - recorded as a test failure
            error = str(exc)
            raise
        finally:
            if block is not None:
                self.last_block = block
            elapsed = int((time.perf_counter() - started) * 1000)
            print(
                f"    <- {step_label}: {status if status is not None else '-'} "
                f"({elapsed} ms){' ERROR ' + error[:120] if error else ''}",
                flush=True,
            )
            if case is not None:
                case.steps.append(
                    StepRecord(
                        label=step_label,
                        method=method,
                        path=resolved,
                        status=status,
                        expected=expected,
                        ok=error is None,
                        duration_ms=elapsed,
                        request=self._describe_request(params, body, files),
                        response=(json.dumps(download_info, ensure_ascii=False) if download_info else text[:3000]),
                        error=error,
                        download=download_info,
                    )
                )

    @staticmethod
    def _describe_request(params, body, files) -> str:
        payload: dict[str, Any] = {}
        if params:
            payload["params"] = params
        if body is not None:
            payload["body"] = body
        if files is not None:
            payload["files"] = files
        text = json.dumps(payload, ensure_ascii=False) if payload else ""
        return text[:3000]

    # --- screenshots ----------------------------------------------------

    def capture_case(self, case: CaseRecord) -> None:
        screenshot_dir = self.recorder.out_dir / "screenshots"
        screenshot_dir.mkdir(parents=True, exist_ok=True)
        target = screenshot_dir / f"{case.id}.png"
        try:
            if self.last_block is not None and self.last_block.count():
                self.last_block.scroll_into_view_if_needed(timeout=5000)
                self.page.wait_for_timeout(150)
            self.page.screenshot(path=str(target), full_page=False, timeout=8000)
            case.screenshot = str(target.relative_to(self.recorder.out_dir))
        except Exception as exc:  # noqa: BLE001 - screenshot is diagnostic
            case.error = (case.error or "") + f"\n截图失败: {exc}"

    def capture_failure(self, case: CaseRecord) -> None:
        screenshot_dir = self.recorder.out_dir / "screenshots"
        target = screenshot_dir / f"{case.id}-failure.png"
        try:
            self.page.screenshot(path=str(target), full_page=True)
            case.failure_screenshot = str(target.relative_to(self.recorder.out_dir))
        except Exception:  # noqa: BLE001 - best effort
            pass
