import configparser
from pathlib import Path

import yaml

import launcher

TOPOLOGY = yaml.safe_load((Path(__file__).parent.parent / "topology.yaml").read_text())


def programs(vm, topology=TOPOLOGY):
    conf = configparser.RawConfigParser()
    conf.read_string(launcher.supervisor_config(topology, vm))
    return {s.removeprefix("program:"): conf[s]["command"] for s in conf.sections() if s.startswith("program:")}


def test_runs_only_this_vms_apps_plus_the_agent():
    assert set(programs("vm-1")) == {"vm-agent", "app-a"}


def test_app_is_told_its_port_and_where_its_dependencies_are():
    command = programs("vm-1")["app-a"]
    assert "--port 8001" in command
    assert "--dep app-b=http://vm-2:8002" in command


def test_two_apps_on_one_vm():
    topology = TOPOLOGY | {"vms": [{"name": "vm-1", "apps": ["app-a", "app-b", "app-c"]}]}
    assert set(programs("vm-1", topology)) == {"vm-agent", "app-a", "app-b", "app-c"}
