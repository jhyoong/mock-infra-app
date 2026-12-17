"""Polls every VM and app, works out their status and logs the changes."""
import asyncio
from collections import deque
from datetime import datetime, timezone

import httpx

from topology import label

VM_AGENT_PORT = 9100


class HealthChecker:
    def __init__(self, topology, ops, http):
        self.topology, self.ops, self.http = topology, ops, http
        self.vms, self.apps = {}, {}
        self.events = deque(maxlen=200)  # newest first

    def log(self, kind, target, text, status=None):
        self.events.appendleft({
            "time": datetime.now(timezone.utc).isoformat(),
            "kind": kind, "target": target, "text": text, "status": status,
        })

    async def poll(self):
        states = await asyncio.to_thread(self.ops.states, self.topology.vms)
        vms = await asyncio.gather(*(self._check_vm(vm, states[vm]) for vm in self.topology.vms))
        apps = await asyncio.gather(*(self._check_app(app, states) for app in self.topology.apps))
        self.vms = self._record(self.vms, dict(zip(self.topology.vms, vms)))
        self.apps = self._record(self.apps, dict(zip(self.topology.apps, apps)))

    def all_healthy(self):
        return all(item["status"] == "healthy" for item in [*self.vms.values(), *self.apps.values()])

    def _record(self, before, now):
        for name, item in now.items():
            if name in before and before[name]["status"] != item["status"]:
                word = "healthy again" if item["status"] == "healthy" else item["status"]
                self.log("change", name, f"{label(name)} is {word}", item["status"])
        return now

    async def _check_vm(self, vm, state):
        status, reason = "down", "Powered off"
        if state == "frozen":
            reason = "Frozen, not responding"
        elif state == "running":
            try:
                (await self.http.get(f"http://{vm}:{VM_AGENT_PORT}/")).raise_for_status()
                status, reason = "healthy", "Answering heartbeats"
            except httpx.HTTPError:
                reason = "Not answering heartbeats"
        return {"label": label(vm), "apps": self.topology.vms[vm], "state": state,
                "status": status, "reason": reason}

    async def _check_app(self, app, vm_states):
        spec = self.topology.apps[app]
        vm, vm_state = spec["vm"], vm_states[spec["vm"]]
        result = {"label": label(app), **spec, "running": False, "latency_ms": 0, "error_rate": 0,
                  "status": "down"}
        if vm_state != "running":
            word = "frozen" if vm_state == "frozen" else "powered off"
            return result | {"reason": f"{label(vm)} is {word}"}
        try:
            answer = (await self.http.get(f"http://{vm}:{spec['port']}/status")).raise_for_status().json()
        except httpx.ConnectError:
            return result | {"reason": "Process stopped"}
        except httpx.HTTPError:
            return result | {"running": True, "reason": "Not responding"}
        return result | {"running": True} | {
            key: answer[key] for key in ("status", "reason", "latency_ms", "error_rate")}
