"""Powers VMs and apps on and off through the host's Docker socket. All calls block."""
import docker

CONTAINER_PREFIX = "incident-sim-"
STATES = {"running": "running", "paused": "frozen"}  # anything else counts as stopped


class Conflict(Exception):
    """The action makes no sense in the current state."""


class DockerOps:
    def __init__(self):
        self.client = docker.from_env()

    def _container(self, vm):
        try:
            return self.client.containers.get(CONTAINER_PREFIX + vm)
        except docker.errors.NotFound:
            raise Conflict(f"{vm} has no container. Is it in docker-compose.yml?") from None

    def _require(self, vm, *allowed):
        container = self._container(vm)
        state = STATES.get(container.status, "stopped")
        if state not in allowed:
            raise Conflict(f"{vm} is {state}")
        return container

    def states(self, vms):
        containers = self.client.containers.list(all=True, filters={"name": CONTAINER_PREFIX})
        found = {container.name: container.status for container in containers}
        return {vm: STATES.get(found.get(CONTAINER_PREFIX + vm), "stopped") for vm in vms}

    def stop_vm(self, vm):
        container = self._container(vm)
        if container.status == "paused":
            container.unpause()
        container.stop(timeout=2)

    def start_vm(self, vm):
        self._require(vm, "running", "stopped").start()

    def freeze_vm(self, vm):
        self._require(vm, "running").pause()

    def unfreeze_vm(self, vm):
        self._require(vm, "frozen").unpause()

    def stop_app(self, vm, app):
        self._supervisorctl(vm, "stop", app)

    def start_app(self, vm, app):
        self._supervisorctl(vm, "start", app)

    def start_all_apps(self, vm):
        self._supervisorctl(vm, "start", "all")

    def _supervisorctl(self, vm, verb, target):
        result = self._require(vm, "running").exec_run(["supervisorctl", verb, target])
        output = result.output.decode().strip()
        already_done = "already started" in output or "not running" in output
        if result.exit_code != 0 and not already_done:
            raise Conflict(f"could not {verb} {target}: {output}")
