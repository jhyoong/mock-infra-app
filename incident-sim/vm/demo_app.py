"""Demo app. App A, B and C all run this code with different arguments.

/health   what a user (or OneUptime) sees: delay and errors apply, and dependencies are really called
/status   what the controller polls: always instant, reports this app's state and why
/degrade  sets the delay and error rate
"""
import argparse
import asyncio
import random
from contextlib import asynccontextmanager

import httpx
import uvicorn
from fastapi import FastAPI, Response
from pydantic import BaseModel, Field

parser = argparse.ArgumentParser()
parser.add_argument("--name", required=True)
parser.add_argument("--port", type=int, required=True)
parser.add_argument("--dep", action="append", default=[], metavar="NAME=URL")
args = parser.parse_args()

dependencies = dict(dep.split("=", 1) for dep in args.dep)
dependency_status = {}  # refreshed every second, so /status never waits on a hung dependency
faults = {"latency_ms": 0, "error_rate": 0}
client = httpx.AsyncClient(trust_env=False)


async def check_dependency(name):
    try:
        response = await client.get(dependencies[name] + "/status", timeout=1)
        dependency_status[name] = response.json()["status"]
    except httpx.HTTPError:
        dependency_status[name] = "down"


async def check_dependencies():
    await asyncio.gather(*map(check_dependency, dependencies))


async def watch_dependencies():
    while True:
        await asyncio.sleep(1)
        await check_dependencies()


@asynccontextmanager
async def lifespan(_):
    await check_dependencies()
    watcher = asyncio.create_task(watch_dependencies())
    yield
    watcher.cancel()


app = FastAPI(title=args.name, lifespan=lifespan)


def evaluate():
    """This app's status and the reason for it, worst problem first."""
    for bad in ("down", "impacted"):
        for name, status in dependency_status.items():
            if status == bad:
                return "impacted", f"{name.replace('-', ' ').title()} is {bad}"
    own = []
    if faults["latency_ms"]:
        own.append(f"{faults['latency_ms']} ms delay")
    if faults["error_rate"]:
        own.append(f"{faults['error_rate']}% errors")
    if own:
        return "degraded", ", ".join(own)
    for name, status in dependency_status.items():
        if status == "degraded":
            return "degraded", f"{name.replace('-', ' ').title()} is degraded"
    return "healthy", "Responding normally"


@app.get("/status")
async def status():
    state, reason = evaluate()
    return {"app": args.name, "status": state, "reason": reason, **faults}


@app.get("/")
@app.get("/health")
async def health(response: Response):
    await asyncio.sleep(faults["latency_ms"] / 1000)
    if random.random() * 100 < faults["error_rate"]:
        response.status_code = 500
    elif evaluate()[0] == "impacted":
        response.status_code = 503
    else:
        try:
            for url in dependencies.values():
                (await client.get(url + "/health", timeout=120)).raise_for_status()
        except httpx.HTTPError:
            response.status_code = 502
    return await status()


class Faults(BaseModel):
    latency_ms: int | None = Field(None, ge=0, le=60000)
    error_rate: int | None = Field(None, ge=0, le=100)


@app.post("/degrade")
async def degrade(body: Faults):
    faults.update(body.model_dump(exclude_none=True))
    return await status()


uvicorn.run(app, host="0.0.0.0", port=args.port, log_level="warning")
