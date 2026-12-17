# Incident Simulation Environment - Design

## Purpose

A mock infrastructure stack for testing an incident management platform (OneUptime). It simulates apps, shared apps and VMs, and lets you trigger failures from a web UI or REST API. It is only a control panel for the sample VMs and apps: incident management is handled by OneUptime, the application being demoed.

Example scenarios:

- App A goes down (only A is affected)
- App B, a shared app, goes down and impacts App A and App C
- A VM goes down and takes down the apps on it, plus anything that depends on them

## Decisions

| Topic | Decision |
|---|---|
| Host | Internal cloud VM running Ubuntu |
| VMs | Simulated with containers, not real VMs |
| Packaging | Docker Compose |
| Size | 3 apps, 3 VMs |
| Failure types | Hard failures (down), plus degraded states (slow, errors) |
| Control | Web UI for manual control, plus REST API for scripts and preset scenarios |
| UI design | "Rack" layout (sample: `design-samples/rack.html`) |
| Authentication | None (internal use only) |
| Alerting | Out of scope for now. Later: generic JSON webhook to OneUptime, or OneUptime polls the health URLs |

## Project structure

```
incident-sim/
├── docker-compose.yml      # 3 "VM" containers + controller
├── topology.yaml           # VMs, apps, dependencies, preset scenarios (the one file to edit)
├── README.md               # how to run, UI walkthrough, curl examples
│
├── vm/                     # one image, used by vm-1, vm-2, vm-3
│   ├── Dockerfile          # Python + supervisord
│   ├── requirements.txt
│   ├── launcher.py         # reads topology.yaml, starts the apps assigned to this VM
│   ├── vm_agent.py         # VM heartbeat endpoint (answers = "VM is up")
│   └── demo_app.py         # demo app code shared by App A, B and C
│
└── controller/
    ├── Dockerfile
    ├── requirements.txt
    ├── main.py             # REST API + serves the web UI
    ├── topology.py         # loads topology.yaml
    ├── docker_ops.py       # stop/start/freeze VMs, stop/start apps (via Docker socket)
    ├── health.py           # polls VMs and apps every few seconds, works out status
    └── static/
        ├── index.html      # web UI
        ├── app.js          # rack view, controls, event log
        └── style.css
```

## Topology

| VM | Hosts | Depends on |
|---|---|---|
| vm-1 | App A (web app) | App B |
| vm-2 | App B (shared API) | none |
| vm-3 | App C (second business app) | App B |

Example `topology.yaml`:

```yaml
vms:
  - name: vm-1
    apps: [app-a]
  - name: vm-2
    apps: [app-b]
  - name: vm-3
    apps: [app-c]

apps:
  app-a: { port: 8001, depends_on: [app-b] }
  app-b: { port: 8002, depends_on: [] }
  app-c: { port: 8003, depends_on: [app-b] }

scenarios:
  shared-api-outage: [{ action: stop_app, target: app-b }]
  vm-2-failure:      [{ action: stop_vm,  target: vm-2 }]
  slow-shared-api:   [{ action: degrade,  target: app-b, latency_ms: 2000 }]
```

To put two apps on the same VM, list both under that VM's `apps`.

## How it works

1. **VM containers (vm-1 to vm-3):** each runs its apps under supervisord. A small VM agent answers heartbeat requests to show the VM is up.
2. **Demo apps:** one Python service, configured per app. Each app makes real calls to its dependencies, so failures spread naturally. Each app has a health endpoint that reflects its own state and its dependencies.
3. **Controller:** serves the web UI and REST API. It controls the VM containers through the host's Docker socket.
4. **Health checker (part of the controller):** polls every VM and app every few seconds and records state changes in an event log.

## Failure actions

| Action | What happens |
|---|---|
| Stop app | The app's process is stopped inside its VM |
| Stop VM | The container stops, so the VM is "powered off" and all its apps go down |
| Freeze VM | The container is paused, so the VM hangs and stops responding |
| Degrade app | The app adds delay and/or fails a percentage of requests |
| Reset | Everything goes back to healthy |

## Status colours (web UI)

| Colour | Meaning |
|---|---|
| Green | Healthy |
| Amber | Degraded (slow or returning errors, including when caused by a degraded dependency) |
| Orange | Impacted (the app is up, but something it depends on is down) |
| Red | Down (a frozen VM is also red, labelled "Frozen") |

## Web UI

- Rack layout: each VM is a server unit with its apps inside, with status colours and a short reason (e.g. "App B is down")
- VM controls: stop/start, freeze/unfreeze
- App controls: stop/start, plus sliders for delay and error rate
- Each app lists the apps it uses as text. No dependency arrows or cables
- Reset all button
- No preset scenario buttons. Scenarios are run through the REST API only
- Event log of state changes

## Controller REST API

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/status` | Current state of every VM and app |
| GET | `/api/events` | Event log |
| POST | `/api/vms/{vm}/stop` | Power off a VM |
| POST | `/api/vms/{vm}/start` | Power on a VM |
| POST | `/api/vms/{vm}/freeze` | Hang a VM |
| POST | `/api/vms/{vm}/unfreeze` | Resume a hung VM |
| POST | `/api/apps/{app}/stop` | Stop an app |
| POST | `/api/apps/{app}/start` | Start an app |
| POST | `/api/apps/{app}/degrade` | Add delay and/or errors (body: `latency_ms`, `error_rate`) |
| POST | `/api/apps/{app}/restore` | Remove degradation |
| POST | `/api/scenarios/{name}` | Run a preset scenario |
| POST | `/api/reset` | Return everything to healthy |

## Ports (on the Ubuntu VM)

| Port | Use |
|---|---|
| 8080 | Web UI and REST API |
| 8001 - 8003 | App health URLs (App A, B, C) |
| 9101 - 9103 | VM heartbeat URLs (vm-1, vm-2, vm-3) |

## Requirements

- Docker Engine with the Compose plugin on the Ubuntu VM
- Start with `docker compose up -d`

## Security note

The controller mounts the host's Docker socket, which gives it full control of Docker on that VM. Keep the web UI and API on the internal network only.

## Later (not in this build)

- Send state changes to OneUptime through a generic JSON webhook
- Or set up OneUptime monitors that poll the app and VM health URLs
