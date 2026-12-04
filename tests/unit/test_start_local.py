from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import shutil
import subprocess
import threading

import pytest


class _HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path != "/api/v1/health":
            self.send_error(404)
            return
        body = b'{"status":"ok"}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.mark.skipif(os.name != "nt", reason="El lanzador local es un script de Windows.")
def test_existing_env_does_not_enable_demo_seed_implicitly(tmp_path: Path) -> None:
    powershell = shutil.which("powershell.exe") or shutil.which("pwsh.exe") or shutil.which("pwsh")
    if powershell is None:
        pytest.skip("PowerShell no está disponible.")

    project_root = Path(__file__).resolve().parents[2]
    shutil.copy2(project_root / "start-local.ps1", tmp_path / "start-local.ps1")

    fake_bin = tmp_path / "fake-bin"
    fake_bin.mkdir()
    (fake_bin / "docker.cmd").write_text("@echo off\r\nexit /b 0\r\n", encoding="ascii")

    with ThreadingHTTPServer(("127.0.0.1", 0), _HealthHandler) as server:
        port = server.server_address[1]
        server_thread = threading.Thread(target=server.serve_forever, daemon=True)
        server_thread.start()
        env_file = tmp_path / ".env"
        env_file.write_text(
            "UNIFOOD_SECRET_KEY=existing-test-secret\n"
            "POSTGRES_ADMIN_PASSWORD=existing-test-admin\n"
            "UNIFOOD_APP_PASSWORD=existing-test-app\n"
            "UNIFOOD_MIGRATION_PASSWORD=existing-test-migrator\n"
            f"UNIFOOD_PORT={port}\n",
            encoding="utf-8",
        )
        environment = os.environ.copy()
        environment["PATH"] = str(fake_bin) + os.pathsep + environment.get("PATH", "")
        script_path = str(tmp_path / "start-local.ps1").replace("'", "''")
        command = f"function Start-Process {{ param([string]$FilePath) }}; & '{script_path}'"
        try:
            result = subprocess.run(
                [
                    powershell,
                    "-NoLogo",
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-Command",
                    command,
                ],
                cwd=tmp_path,
                env=environment,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
        finally:
            server.shutdown()
            server_thread.join(timeout=5)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "UNIFOOD_DEMO_SEED=true" not in env_file.read_text(encoding="utf-8")
