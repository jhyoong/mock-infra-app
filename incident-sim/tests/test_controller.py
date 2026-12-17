"""Controller API against an in-memory stand-in for the Docker host and the apps on it."""
import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

import topology
from docker_ops import Conflict
from main import create_app

TOPO = topology.load(Path(__file__).parent.parent / "topology.yaml")


class FakeHost:
    def __init__(self):
        self.vms = {vm: "running" for vm in TOPO.vms}
        self.stopped = set()
        self.faults = {app: {"latency_ms": 0, "error_rate": 0} for app in TOPO.apps}

    # what docker_ops does
    def states(self, vms):
        return {vm: self.vms[vm] for vm in vms}

    def stop_vm(self, vm):
        self.vms[vm] = "stopped"

    def start_vm(self, vm):
        self.vms[vm] = "running"
        for app in TOPO.vms[vm]:
            self.start_app(vm, app)

    def freeze_vm(self, vm):
        if self.vms[vm] != "running":
            raise Conflict(f"{vm} is {self.vms[vm]}")
        self.vms[vm] = "frozen"

    def unfreeze_vm(self, vm):
        self.vms[vm] = "running"

    def stop_app(self, vm, app):
        self.stopped.add(app)

    def start_app(self, vm, app):
        if app in self.stopped:
            self.stopped.remove(app)
            self.faults[app] = {"latency_ms": 0, "error_rate": 0}

    def start_all_apps(self, vm):
        for app in TOPO.vms[vm]:
            self.start_app(vm, app)

    # what the apps answer
    def app_status(self, app):
        if self.vms[TOPO.apps[app]["vm"]] != "running" or app in self.stopped:
            return "down", ""
        for dep in TOPO.apps[app]["depends_on"]:
            if self.app_status(dep)[0] == "down":
                return "impacted", f"{topology.label(dep)} is down"
        return ("degraded", "slow") if any(self.faults[app].values()) else ("healthy", "Responding normally")

    def respond(self, request):
        if request.url.port == 9100:
            return httpx.Response(200)
        app = next(a for a, spec in TOPO.apps.items() if spec["port"] == request.url.port)
        assert request.url.host == TOPO.apps[app]["vm"]
        status, reason = self.app_status(app)
        if status == "down":
            raise httpx.ConnectError("refused")
        if request.url.path == "/degrade":
            self.faults[app].update(json.loads(request.content))
        return httpx.Response(200, json={"status": status, "reason": reason, **self.faults[app]})


@pytest.fixture
def host():
    return FakeHost()


@pytest.fixture
def api(host):
    http = httpx.AsyncClient(transport=httpx.MockTransport(host.respond))
    with TestClient(create_app(TOPO, host, http)) as client:
        yield client


def statuses(api):
    body = api.get("/api/status").json()
    return {name: item["status"] for name, item in (body["vms"] | body["apps"]).items()}


def reason(api, app):
    return api.get("/api/status").json()["apps"][app]["reason"]


def test_everything_starts_healthy(api):
    assert set(statuses(api).values()) == {"healthy"}
    assert api.get("/api/events").json() == []


def test_status_describes_the_topology(api):
    body = api.get("/api/status").json()
    assert body["vms"]["vm-1"] == {"label": "VM 1", "apps": ["app-a"], "state": "running",
                                   "status": "healthy", "reason": "Answering heartbeats"}
    assert body["apps"]["app-a"] == {
        "label": "App A", "vm": "vm-1", "role": "Web app", "port": 8001, "depends_on": ["app-b"],
        "running": True, "latency_ms": 0, "error_rate": 0,
        "status": "healthy", "reason": "Responding normally"}


def test_stopping_the_shared_app_impacts_its_users(api):
    assert api.post("/api/apps/app-b/stop").status_code == 200
    assert statuses(api) == {"vm-1": "healthy", "vm-2": "healthy", "vm-3": "healthy",
                             "app-a": "impacted", "app-b": "down", "app-c": "impacted"}
    assert reason(api, "app-b") == "Process stopped"
    api.post("/api/apps/app-b/start")
    assert set(statuses(api).values()) == {"healthy"}


def test_stopping_a_vm_takes_its_apps_down(api):
    api.post("/api/vms/vm-2/stop")
    assert statuses(api)["vm-2"] == statuses(api)["app-b"] == "down"
    assert reason(api, "app-b") == "VM 2 is powered off"


def test_frozen_vm_is_down_and_says_so(api):
    api.post("/api/vms/vm-2/freeze")
    vm = api.get("/api/status").json()["vms"]["vm-2"]
    assert (vm["state"], vm["status"], vm["reason"]) == ("frozen", "down", "Frozen, not responding")
    assert reason(api, "app-b") == "VM 2 is frozen"
    api.post("/api/vms/vm-2/unfreeze")
    assert statuses(api)["vm-2"] == "healthy"


def test_degrade_and_restore(api):
    api.post("/api/apps/app-b/degrade", json={"latency_ms": 500, "error_rate": 20})
    app = api.get("/api/status").json()["apps"]["app-b"]
    assert (app["status"], app["latency_ms"], app["error_rate"]) == ("degraded", 500, 20)
    api.post("/api/apps/app-b/restore")
    assert statuses(api)["app-b"] == "healthy"


def test_events_record_the_action_then_the_changes_newest_first(api):
    api.post("/api/apps/app-b/stop")
    events = api.get("/api/events").json()
    assert events[-1] | {"time": ""} == {"time": "", "kind": "action", "target": "app-b",
                                         "text": "Stopped App B", "status": None}
    changes = {e["text"]: e["status"] for e in events[:-1]}
    assert changes == {"App B is down": "down", "App A is impacted": "impacted", "App C is impacted": "impacted"}
    api.post("/api/apps/app-b/start")
    assert "App B is healthy again" in [e["text"] for e in api.get("/api/events").json()]


def test_reset_repairs_everything(api):
    api.post("/api/vms/vm-1/stop")
    api.post("/api/vms/vm-2/freeze")
    api.post("/api/apps/app-c/degrade", json={"latency_ms": 500})
    assert api.post("/api/reset").status_code == 200
    assert set(statuses(api).values()) == {"healthy"}
    api.post("/api/apps/app-c/stop")
    api.post("/api/reset")
    assert set(statuses(api).values()) == {"healthy"}


def test_scenarios_start_from_a_healthy_state(api):
    api.post("/api/scenarios/shared-api-outage")
    assert statuses(api)["app-b"] == "down"
    api.post("/api/scenarios/slow-shared-api")
    assert api.get("/api/status").json()["apps"]["app-b"]["latency_ms"] == 2000
    api.post("/api/scenarios/vm-2-failure")
    assert statuses(api)["vm-2"] == "down"


def test_unknown_names_are_404(api):
    for path in ("vms/nope/stop", "apps/nope/stop", "apps/nope/degrade", "scenarios/nope"):
        assert api.post(f"/api/{path}", json={}).status_code == 404, path
    assert api.post("/api/vms/vm-1/explode").status_code in (404, 422)


def test_impossible_actions_are_409_with_a_reason(api):
    api.post("/api/vms/vm-2/stop")
    response = api.post("/api/vms/vm-2/freeze")
    assert (response.status_code, response.json()["detail"]) == (409, "vm-2 is stopped")
    response = api.post("/api/apps/app-b/degrade", json={"latency_ms": 5})
    assert (response.status_code, response.json()["detail"]) == (409, "App B is not responding")


def test_degrade_rejects_nonsense(api):
    assert api.post("/api/apps/app-b/degrade", json={"error_rate": 101}).status_code == 422


def test_ui_is_served(api):
    assert "Incident simulator" in api.get("/").text
