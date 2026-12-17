"""Loads topology.yaml and rejects mistakes early, with a readable message."""
from dataclasses import dataclass
from graphlib import CycleError, TopologicalSorter

import yaml

APP_ACTIONS = {"stop_app", "start_app", "degrade", "restore"}
VM_ACTIONS = {"stop_vm", "start_vm", "freeze_vm", "unfreeze_vm"}


@dataclass
class Topology:
    vms: dict[str, list[str]]  # VM name -> app names
    apps: dict[str, dict]      # app name -> vm, role, port, depends_on
    scenarios: dict[str, list[dict]]


def label(name):
    """vm-1 -> VM 1, app-a -> App A"""
    return " ".join("VM" if word == "vm" else word.capitalize() for word in name.split("-"))


def load(path):
    with open(path) as file:
        return parse(yaml.safe_load(file))


def parse(raw):
    vms = {vm["name"]: vm["apps"] for vm in raw["vms"]}
    placed = [app for apps in vms.values() for app in apps]
    apps = {}
    for name, app in raw["apps"].items():
        if placed.count(name) != 1:
            raise ValueError(f"{name} must be listed under exactly one VM")
        apps[name] = {
            "vm": next(vm for vm, hosted in vms.items() if name in hosted),
            "role": app.get("role", "App"),
            "port": app["port"],
            "depends_on": app.get("depends_on", []),
        }
    for name in placed:
        if name not in apps:
            raise ValueError(f"{name} is listed under a VM but not defined under apps")
    for name, app in apps.items():
        for dependency in app["depends_on"]:
            if dependency not in apps:
                raise ValueError(f"{name} depends on unknown app {dependency}")
    try:
        TopologicalSorter({name: app["depends_on"] for name, app in apps.items()}).prepare()
    except CycleError as error:
        raise ValueError(f"dependency cycle: {' -> '.join(error.args[1])}") from error

    scenarios = raw.get("scenarios", {})
    for scenario, steps in scenarios.items():
        for step in steps:
            action, target = step["action"], step["target"]
            if action not in APP_ACTIONS | VM_ACTIONS:
                raise ValueError(f"scenario {scenario}: unknown action {action}")
            if target not in (apps if action in APP_ACTIONS else vms):
                raise ValueError(f"scenario {scenario}: {action} cannot target {target}")
    return Topology(vms, apps, scenarios)
