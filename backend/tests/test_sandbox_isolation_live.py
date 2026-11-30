"""Exercise the existing sandbox with inert synthetic tests, only when available."""

import asyncio
import shutil
import subprocess
from unittest.mock import AsyncMock

import pytest

from app.core.config import get_settings
from app.services.fix_validation import _sandbox_tests
from app.services.github_fix_service import GitHubFixClient


def test_real_docker_isolation(monkeypatch):
    docker = shutil.which("docker")
    if not docker:
        pytest.skip(
            "Docker executable unavailable; real sandbox isolation was not executed"
        )
    try:
        ready = subprocess.run([docker, "info"], capture_output=True, timeout=15)
        image = subprocess.run(
            [docker, "image", "inspect", get_settings().fix_sandbox_image],
            capture_output=True,
            timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired):
        pytest.skip("Docker daemon/image check unavailable; no host fallback")
    if ready.returncode or image.returncode:
        pytest.skip("Docker daemon or trusted local image unavailable; no image pulled")
    tests = """import os
from pathlib import Path
import socket
import pytest

def test_non_root_and_no_secrets():
    assert os.geteuid() != 0
    assert not any(os.environ.get(k) for k in ['GROQ_API_KEY', 'GEMINI_API_KEY', 'GITHUB_TOKEN'])
    assert not Path('/var/run/docker.sock').exists()

def test_read_only_and_no_privileges():
    for filename in ['/workspace/forbidden-write', '/forbidden-write']:
        with pytest.raises(OSError):
            Path(filename).write_text('probe')
    status = Path('/proc/self/status').read_text()
    assert 'NoNewPrivs:\\t1' in status
    cap = next(line.split()[1] for line in status.splitlines() if line.startswith('CapEff:'))
    assert int(cap, 16) == 0

def test_no_network():
    with pytest.raises(OSError):
        socket.create_connection(('192.0.2.1', 80), timeout=.2)
"""
    files = {"main.py": "value = 1\n", "tests/test_isolation.py": tests}
    monkeypatch.setattr(
        GitHubFixClient, "validation_snapshot", AsyncMock(return_value=(files, None))
    )
    result = asyncio.run(
        _sandbox_tests(
            {
                "source": {
                    "repository": "fixture/repo",
                    "branch": "fixture",
                    "sha": "a" * 40,
                }
            },
            [{"path": "main.py", "language": "python", "corrected": "value = 2\n"}],
        )
    )
    assert len(result) == 2
    assert all(check["status"] == "passed" for check in result), result
