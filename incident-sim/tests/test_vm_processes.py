"""Runs the real demo app and VM agent as processes and talks to them over HTTP."""
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

VM_DIR = Path(__file__).parent.parent / "vm"


def wait_for(check, timeout=10):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if result := check():
                return result
        except httpx.HTTPError:
            pass
        time.sleep(0.1)
    raise AssertionError("condition not met in time")


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def spawn():
    running = []

    def start(script, *args):
        port = free_port()
        process = subprocess.Popen([sys.executable, VM_DIR / script, "--port", str(port), *args])
        running.append(process)
        url = f"http://127.0.0.1:{port}"
        wait_for(lambda: httpx.get(url + "/health").status_code)
        return url, process

    yield start
    for process in running:
        process.kill()
        process.wait()


@pytest.fixture
def pair(spawn):
    """App B, and App A which depends on it."""
    b, b_process = spawn("demo_app.py", "--name", "app-b")
    a, _ = spawn("demo_app.py", "--name", "app-a", "--dep", f"app-b={b}")
    return a, b, b_process


def status(url):
    return httpx.get(url + "/status").json()


def test_agent_answers_heartbeats(spawn):
    url, _ = spawn("vm_agent.py", "--name", "vm-1")
    assert httpx.get(url + "/health").json() == {"vm": "vm-1", "status": "up"}


def test_healthy_app(pair):
    a, _, _ = pair
    assert httpx.get(a + "/health").status_code == 200
    assert status(a) == {"app": "app-a", "status": "healthy", "reason": "Responding normally",
                         "latency_ms": 0, "error_rate": 0}


def test_dead_dependency_impacts_the_app(pair):
    a, _, b_process = pair
    b_process.kill()
    wait_for(lambda: status(a)["status"] == "impacted")
    assert status(a)["reason"] == "App B is down"
    assert httpx.get(a + "/health").status_code == 503


def test_delay_slows_the_app_and_its_dependents_but_not_the_status_check(pair):
    a, b, _ = pair
    httpx.post(b + "/degrade", json={"latency_ms": 700})
    assert httpx.get(b + "/health").elapsed.total_seconds() >= 0.7
    assert httpx.get(a + "/health").elapsed.total_seconds() >= 0.7
    response = httpx.get(b + "/status")
    assert response.elapsed.total_seconds() < 0.5
    assert (response.json()["status"], response.json()["reason"]) == ("degraded", "700 ms delay")
    wait_for(lambda: status(a)["reason"] == "App B is degraded")
    assert status(a)["status"] == "degraded"


def test_errors_fail_requests_in_the_app_and_its_dependents(pair):
    a, b, _ = pair
    httpx.post(b + "/degrade", json={"error_rate": 100})
    assert httpx.get(b + "/health").status_code == 500
    assert httpx.get(a + "/health").status_code == 502


def test_degrade_keeps_settings_that_are_not_sent(pair):
    _, b, _ = pair
    httpx.post(b + "/degrade", json={"latency_ms": 100})
    httpx.post(b + "/degrade", json={"error_rate": 20})
    assert status(b)["reason"] == "100 ms delay, 20% errors"


def test_degrade_rejects_nonsense(pair):
    _, b, _ = pair
    assert httpx.post(b + "/degrade", json={"error_rate": 101}).status_code == 422
