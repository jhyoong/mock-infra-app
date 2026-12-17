# Incident simulator

Three simulated VMs running three small apps, with a control panel for breaking them. Use it to give an incident management platform (OneUptime) something to detect. See [the design](../incident-sim-design.md).

App A (VM 1) and App C (VM 3) both depend on App B (VM 2).

## Run it

Needs Docker Engine with the Compose plugin.

```
docker compose up -d --build
```

Open `http://<host>:8080`. To remove everything: `docker compose down`.

**Keep it on an internal network.** There is no login, and the controller has the host's Docker socket.

## Web UI

- Each rack unit is a VM with its apps inside. Green is healthy, amber degraded, orange impacted (up, but something it depends on is down), red down.
- **Stop / Start** powers a VM or an app off and on. **Freeze** hangs a VM: it stays on but stops answering.
- **Delay** and **Errors** slow an app down or make a share of its requests fail. Restarting an app or its VM clears both.
- **Reset all** makes everything healthy again.
- The event log lists your actions (bold) and the status changes that followed. It is kept in memory only.

## REST API

Interactive docs are at `http://<host>:8080/docs`.

```
SIM=http://localhost:8080/api

curl $SIM/status
curl $SIM/events

curl -X POST $SIM/vms/vm-2/stop        # or start, freeze, unfreeze
curl -X POST $SIM/apps/app-b/stop      # or start, restore
curl -X POST $SIM/apps/app-b/degrade -H 'Content-Type: application/json' \
     -d '{"latency_ms": 2000, "error_rate": 30}'

curl -X POST $SIM/scenarios/shared-api-outage   # or vm-2-failure, slow-shared-api
curl -X POST $SIM/reset
```

- `error_rate` is a percentage (0 to 100). `latency_ms` goes up to 60000. A setting you leave out keeps its value.
- A scenario resets everything first, so it always starts from a healthy state.
- Reset waits for everything to be healthy, up to 20 seconds.
- An action that is not possible right now (such as freezing a stopped VM) returns 409 with the reason.

## URLs to monitor

| URL | What it is |
|---|---|
| `http://<host>:8001/health` to `8003` | App A, B, C |
| `http://<host>:9101/` to `9103` | Heartbeat of VM 1, 2, 3 |

App health responses: 200 when working (slowly, if a delay is set), 500 for an injected error, 502 when a call to a dependency failed, 503 when a dependency is down. A stopped app or VM refuses connections, and a frozen VM times out.

## Change the topology

Edit `topology.yaml`, then run `docker compose restart`.

Docker fixes published ports per container, so if you **move an app to another VM**, also move its port line (such as `"8002:8002"`) in `docker-compose.yml`. If you **add a VM**, add a service for it there too. Then run `docker compose up -d --force-recreate`.

## Tests

```
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
.venv/bin/pytest
SIM_E2E=1 .venv/bin/pytest tests/test_e2e.py   # needs the stack running; resets it
```
