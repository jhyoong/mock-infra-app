"""REST API and web UI."""
import asyncio
import logging
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import topology as topo
from docker_ops import Conflict, DockerOps
from health import HealthChecker

POLL_SECONDS = 2
RESET_TIMEOUT_SECONDS = 20
NO_FAULTS = {"latency_ms": 0, "error_rate": 0}
DONE = {"stop": "Stopped", "start": "Started", "freeze": "Froze", "unfreeze": "Unfroze"}


class Faults(BaseModel):
    latency_ms: int | None = Field(None, ge=0, le=60000)
    error_rate: int | None = Field(None, ge=0, le=100, description="Percent of requests that fail")


def create_app(topology=None, ops=None, http=None):
    topology = topology or topo.load(os.environ.get("TOPOLOGY", "/etc/topology.yaml"))
    ops = ops or DockerOps()
    http = http or httpx.AsyncClient(timeout=1, trust_env=False)
    checker = HealthChecker(topology, ops, http)
    changing = asyncio.Lock()  # one change or poll at a time, so the event log reads in order

    async def poll_forever():
        while True:
            await asyncio.sleep(POLL_SECONDS)
            try:
                async with changing:
                    await checker.poll()
            except Exception:
                logging.exception("Health poll failed")

    @asynccontextmanager
    async def lifespan(_):
        await checker.poll()
        poller = asyncio.create_task(poll_forever())
        yield
        poller.cancel()

    app = FastAPI(title="Incident simulator", lifespan=lifespan)

    @app.exception_handler(Conflict)
    async def conflict(_, error):
        return JSONResponse({"detail": str(error)}, status_code=409)

    async def set_faults(name, faults):
        spec = topology.apps[name]
        try:
            response = await http.post(f"http://{spec['vm']}:{spec['port']}/degrade", json=faults)
            response.raise_for_status()
        except httpx.HTTPError:
            raise Conflict(f"{topo.label(name)} is not responding") from None
        return response.json()

    async def act(action, target, **faults):
        """Carry out one action. The names are the ones used in topology.yaml scenarios."""
        if action == "degrade":
            now = await set_faults(target, faults)
            text = f"Degraded {topo.label(target)}: {now['latency_ms']} ms delay, {now['error_rate']}% errors"
        elif action == "restore":
            await set_faults(target, NO_FAULTS)
            text = f"Restored {topo.label(target)}"
        else:
            where = [topology.apps[target]["vm"], target] if target in topology.apps else [target]
            await asyncio.to_thread(getattr(ops, action), *where)
            text = f"{DONE[action.split('_')[0]]} {topo.label(target)}"
        checker.log("action", target, text)

    async def reset():
        states = await asyncio.to_thread(ops.states, topology.vms)
        for vm, state in states.items():
            if state == "stopped":
                await asyncio.to_thread(ops.start_vm, vm)  # its apps start with it, without faults
                continue
            if state == "frozen":
                await asyncio.to_thread(ops.unfreeze_vm, vm)
            await asyncio.to_thread(ops.start_all_apps, vm)
            for name in topology.vms[vm]:
                try:
                    await set_faults(name, NO_FAULTS)
                except Conflict:
                    pass  # still starting, so it has no faults
        checker.log("action", None, "Reset everything")
        deadline = time.monotonic() + RESET_TIMEOUT_SECONDS
        await checker.poll()
        while not checker.all_healthy() and time.monotonic() < deadline:
            await asyncio.sleep(0.5)
            await checker.poll()

    def status():
        return {"vms": checker.vms, "apps": checker.apps}

    async def act_and_report(known, action, target, **faults):
        if target not in known:
            raise HTTPException(404, f"Unknown name: {target}")
        async with changing:
            await act(action, target, **faults)
            await checker.poll()
        return status()

    @app.get("/api/status")
    async def get_status():
        return status()

    @app.get("/api/events")
    async def get_events():
        return list(checker.events)

    @app.post("/api/vms/{vm}/{verb}")
    async def change_vm(vm: str, verb: Literal["stop", "start", "freeze", "unfreeze"]):
        return await act_and_report(topology.vms, f"{verb}_vm", vm)

    @app.post("/api/apps/{name}/degrade")
    async def degrade_app(name: str, faults: Faults):
        return await act_and_report(topology.apps, "degrade", name, **faults.model_dump(exclude_none=True))

    @app.post("/api/apps/{name}/restore")
    async def restore_app(name: str):
        return await act_and_report(topology.apps, "restore", name)

    @app.post("/api/apps/{name}/{verb}")
    async def change_app(name: str, verb: Literal["stop", "start"]):
        return await act_and_report(topology.apps, f"{verb}_app", name)

    @app.post("/api/scenarios/{name}")
    async def run_scenario(name: str):
        """Reset, then run the scenario's steps, so it always plays out the same way."""
        if name not in topology.scenarios:
            raise HTTPException(404, f"Unknown scenario: {name}")
        async with changing:
            await reset()
            checker.log("action", None, f"Ran scenario: {name}")
            for step in topology.scenarios[name]:
                await act(**step)
            await checker.poll()
        return status()

    @app.post("/api/reset")
    async def reset_all():
        async with changing:
            await reset()
        return status()

    app.mount("/", StaticFiles(directory=Path(__file__).parent / "static", html=True))
    return app
