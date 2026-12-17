"""Runs against a real stack: docker compose up -d --build && SIM_E2E=1 pytest tests/test_e2e.py"""
import os
import time

import httpx
import pytest

pytestmark = pytest.mark.skipif(not os.environ.get("SIM_E2E"), reason="set SIM_E2E=1 with the stack running")
HOST = "http://127.0.0.1"
sim = httpx.Client(base_url=HOST + ":8080", timeout=60)


def post(path, **body):
    response = sim.post("/api/" + path, json=body)
    assert response.status_code == 200, response.text
    return response


def expect(**wanted):
    """Wait for e.g. app_a='down' to be what the controller reports."""
    wanted = {name.replace("_", "-"): status for name, status in wanted.items()}
    deadline = time.time() + 15
    while time.time() < deadline:
        body = sim.get("/api/status").json()
        seen = {name: item["status"] for name, item in (body["vms"] | body["apps"]).items()}
        if wanted.items() <= seen.items():
            return
        time.sleep(0.3)
    raise AssertionError(f"wanted {wanted}, got {body}")


ALL_HEALTHY = dict.fromkeys(("vm_1", "vm_2", "vm_3", "app_a", "app_b", "app_c"), "healthy")


@pytest.fixture(autouse=True)
def reset():
    post("reset")
    expect(**ALL_HEALTHY)
    yield
    post("reset")


def test_app_a_down_affects_only_app_a():
    post("apps/app-a/stop")
    expect(**ALL_HEALTHY | {"app_a": "down"})
    with pytest.raises(httpx.HTTPError):
        httpx.get(HOST + ":8001/health")
    post("apps/app-a/start")
    expect(**ALL_HEALTHY)


def test_shared_app_down_impacts_a_and_c():
    post("apps/app-b/stop")
    expect(**ALL_HEALTHY | {"app_b": "down", "app_a": "impacted", "app_c": "impacted"})
    assert httpx.get(HOST + ":8001/health").status_code == 503


def test_vm_stop_and_start():
    post("vms/vm-2/stop")
    expect(vm_2="down", app_b="down", app_a="impacted", app_c="impacted", vm_1="healthy")
    with pytest.raises(httpx.HTTPError):
        httpx.get(HOST + ":9102/")
    post("vms/vm-2/start")
    expect(**ALL_HEALTHY)


def test_vm_freeze_and_unfreeze():
    post("vms/vm-2/freeze")
    expect(vm_2="down", app_b="down", app_a="impacted", app_c="impacted")
    with pytest.raises(httpx.TimeoutException):
        httpx.get(HOST + ":9102/", timeout=2)
    assert sim.post("/api/apps/app-b/stop").status_code == 409
    post("vms/vm-2/unfreeze")
    expect(**ALL_HEALTHY)


def test_frozen_vm_can_be_stopped():
    post("vms/vm-2/freeze")
    post("vms/vm-2/stop")
    assert sim.get("/api/status").json()["vms"]["vm-2"]["state"] == "stopped"


def test_slow_shared_api_scenario_spreads():
    post("scenarios/slow-shared-api")
    expect(app_a="degraded", app_b="degraded", app_c="degraded")
    assert httpx.get(HOST + ":8001/health", timeout=10).elapsed.total_seconds() >= 2


def test_scenario_recovers_from_a_previous_outage():
    post("scenarios/vm-2-failure")
    post("scenarios/slow-shared-api")
    expect(vm_2="healthy", app_b="degraded")


def test_heartbeats():
    for port in (9101, 9102, 9103):
        assert httpx.get(f"{HOST}:{port}/").status_code == 200
