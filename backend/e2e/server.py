"""Start a throwaway Easy Hub backend for the browser acceptance run."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path


class BackendServer:
    def __init__(self, backend_dir: Path, port: int) -> None:
        self.backend_dir = backend_dir
        self.port = port
        self.base_url = f"http://127.0.0.1:{port}"
        self.db_path = backend_dir / "e2e" / "run.db"
        self.storage_dir = backend_dir / "e2e" / "run-storage"
        self.log_path = backend_dir / "e2e" / "server.log"
        self.process: subprocess.Popen | None = None
        self.log_handle = None

    def start(self) -> None:
        if self.db_path.exists():
            self.db_path.unlink()
        if self.storage_dir.exists():
            shutil.rmtree(self.storage_dir)
        self.log_handle = open(self.log_path, "wb")
        env = os.environ.copy()
        env["PYTHONPATH"] = str(self.backend_dir)
        env["PYTHONIOENCODING"] = "utf-8"
        env["EASYHUB_DB_URL"] = f"sqlite:///{self.db_path.as_posix()}"
        env["EASYHUB_STORAGE_DIR"] = str(self.storage_dir)
        env["EASYHUB_DEV_MODE"] = "true"
        env["EASYHUB_SEED_ON_START"] = "true"
        env["EASYHUB_TIME_ZONE"] = "Asia/Shanghai"
        self.process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "app.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(self.port),
                "--log-level",
                "warning",
            ],
            cwd=self.backend_dir,
            env=env,
            stdout=self.log_handle,
            stderr=subprocess.STDOUT,
        )
        self._wait_ready()

    def _wait_ready(self, timeout: float = 45.0) -> None:
        deadline = time.time() + timeout
        last_error: str = ""
        while time.time() < deadline:
            if self.process is not None and self.process.poll() is not None:
                break
            try:
                with urllib.request.urlopen(
                    f"{self.base_url}/api/v1/health", timeout=2
                ) as response:
                    if response.status == 200:
                        return
            except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
                last_error = str(exc)
            time.sleep(0.4)
        tail = ""
        if self.log_path.exists():
            tail = self.log_path.read_text(encoding="utf-8", errors="replace")[-4000:]
        raise RuntimeError(
            f"后端未能在 {timeout}s 内启动。最后错误：{last_error}\n--- server.log ---\n{tail}"
        )

    def health(self) -> dict:
        with urllib.request.urlopen(f"{self.base_url}/api/v1/health", timeout=5) as response:
            return json.loads(response.read().decode("utf-8"))

    def stop(self) -> None:
        if self.process is not None and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=8)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=5)
        if self.log_handle is not None:
            self.log_handle.close()
            self.log_handle = None
