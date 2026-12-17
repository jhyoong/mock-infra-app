from pathlib import Path

import pytest

import topology

SHIPPED = Path(__file__).parent.parent / "topology.yaml"


def parse(**changes):
    raw = {
        "vms": [{"name": "vm-1", "apps": ["app-a", "app-b"]}],
        "apps": {"app-a": {"port": 8001, "depends_on": ["app-b"]}, "app-b": {"port": 8002}},
    }
    return topology.parse(raw | changes)


def test_shipped_file_loads():
    topo = topology.load(SHIPPED)
    assert topo.vms == {"vm-1": ["app-a"], "vm-2": ["app-b"], "vm-3": ["app-c"]}
    assert topo.apps["app-a"] == {
        "vm": "vm-1", "role": "Web app", "port": 8001, "depends_on": ["app-b"],
    }
    assert set(topo.scenarios) == {"shared-api-outage", "vm-2-failure", "slow-shared-api"}


def test_two_apps_can_share_a_vm():
    assert parse().apps["app-b"]["vm"] == "vm-1"


@pytest.mark.parametrize("changes, message", [
    ({"vms": [{"name": "vm-1", "apps": ["app-a"]}]}, "app-b"),
    ({"vms": [{"name": "vm-1", "apps": ["app-a", "app-b", "app-x"]}]}, "app-x"),
    ({"vms": [{"name": "vm-1", "apps": ["app-a", "app-b"]}, {"name": "vm-2", "apps": ["app-a"]}]}, "app-a"),
    ({"apps": {"app-a": {"port": 1, "depends_on": ["nope"]}, "app-b": {"port": 2}}}, "nope"),
    ({"apps": {"app-a": {"port": 1, "depends_on": ["app-b"]},
               "app-b": {"port": 2, "depends_on": ["app-a"]}}}, "cycle"),
    ({"scenarios": {"s": [{"action": "explode", "target": "app-a"}]}}, "explode"),
    ({"scenarios": {"s": [{"action": "stop_vm", "target": "app-a"}]}}, "app-a"),
])
def test_mistakes_are_reported(changes, message):
    with pytest.raises(ValueError, match=message):
        parse(**changes)


def test_labels():
    assert topology.label("vm-1") == "VM 1"
    assert topology.label("app-a") == "App A"
