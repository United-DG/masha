#!/usr/bin/env python3
"""Sanitized host status for Masha. Runs as azureuser via systemd timer,

Outputs ONLY: PM2 app name/status/memory/restarts/uptime, failed systemd
units, ssh state. Never env vars, args, logs, or file contents.
Install: /usr/local/lib/masha/host-status.py (root:root 755)
Writes /run/masha/host-status.txt (644) every 30s; Masha only reads it.
No sudo: her unit has NoNewPrivileges, which blocks sudo by design.
"""
import json
import os
import subprocess
import time

PM2 = "/opt/node-v24.22.3-linux-x64/bin/pm2"


def pm2_apps():
    env = dict(os.environ, HOME="/home/azureuser",
               PATH="/opt/node-v24.22.3-linux-x64/bin:/usr/local/bin:/usr/bin:/bin")
    try:
        out = subprocess.run([PM2, "jlist"], capture_output=True, text=True,
                             timeout=20, env=env)
        apps = json.loads(out.stdout or "[]")
    except Exception as e:
        return [f"pm2 (azureuser): unavailable ({type(e).__name__})"]
    if not apps:
        return ["pm2 (azureuser): no apps"]
    lines = ["pm2 apps (azureuser):"]
    now_ms = time.time() * 1000
    for a in apps:
        env_ = a.get("pm2_env", {})
        mem = round(a.get("monit", {}).get("memory", 0) / 1048576)
        up_h = ""
        if env_.get("status") == "online" and env_.get("pm_uptime"):
            up_h = f" up={max(0, (now_ms - env_['pm_uptime'])) / 3600000:.1f}h"
        lines.append(f"- {a.get('name')}: {env_.get('status')} "
                     f"mem={mem}MB restarts={env_.get('restart_time', 0)}{up_h}")
    return lines


def systemd_bits():
    lines = []
    try:
        ssh = subprocess.run(["systemctl", "is-active", "ssh"],
                             capture_output=True, text=True, timeout=10)
        lines.append(f"ssh.service: {ssh.stdout.strip() or 'unknown'}")
        failed = subprocess.run(
            ["systemctl", "--failed", "--no-legend", "--plain"],
            capture_output=True, text=True, timeout=10)
        names = [ln.split()[0] for ln in failed.stdout.splitlines() if ln.strip()]
        lines.append(f"failed units: {', '.join(names) if names else 'none'}")
    except Exception as e:
        lines.append(f"systemd: unavailable ({type(e).__name__})")
    return lines


if __name__ == "__main__":
    print("\n".join(pm2_apps() + systemd_bits()))
