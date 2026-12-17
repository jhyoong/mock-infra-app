"""Starts the VM agent and the apps that topology.yaml assigns to this VM, under supervisord."""
import os

import yaml

CONFIG = "/etc/supervisord.conf"

BASE = """\
[supervisord]
nodaemon=true
user=root
logfile=/dev/null
logfile_maxbytes=0
pidfile=/run/supervisord.pid

[unix_http_server]
file=/run/supervisor.sock

[rpcinterface:supervisor]
supervisor.rpcinterface_factory=supervisor.rpcinterface:make_main_rpcinterface

[supervisorctl]
serverurl=unix:///run/supervisor.sock
"""

PROGRAM = """
[program:{name}]
command={command}
directory=/app
autorestart=true
stopwaitsecs=1
stdout_logfile=/dev/fd/1
stdout_logfile_maxbytes=0
redirect_stderr=true
"""


def supervisor_config(topology, vm_name):
    host_of = {app: vm["name"] for vm in topology["vms"] for app in vm["apps"]}
    config = BASE + PROGRAM.format(
        name="vm-agent", command=f"python vm_agent.py --name {vm_name} --port 9100")
    for name, app in topology["apps"].items():
        if host_of[name] != vm_name:
            continue
        command = f"python demo_app.py --name {name} --port {app['port']}"
        for dependency in app.get("depends_on", []):
            port = topology["apps"][dependency]["port"]
            command += f" --dep {dependency}=http://{host_of[dependency]}:{port}"
        config += PROGRAM.format(name=name, command=command)
    return config


if __name__ == "__main__":
    with open("/etc/topology.yaml") as file:
        topology = yaml.safe_load(file)
    with open(CONFIG, "w") as file:
        file.write(supervisor_config(topology, os.environ["VM_NAME"]))
    os.execvp("supervisord", ["supervisord", "-c", CONFIG])
