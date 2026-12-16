"""Command policy: green (auto) / amber (owner approval) / red (hard deny).

This is accident prevention and an approval gate. The real security boundary
is the OS: masha runs as her own user with no general sudo, alpha/azureuser
files are 700, app+policy code is root-owned read-only, metadata IP is
dropped by nftables for her uid.
"""
import os
import re
import shlex

GREEN, AMBER, RED = "green", "amber", "red"

PROTECTED_PATHS = [
    "/home/azureuser", "/home/ubuntu", "~/x/alpha", "x/alpha2", "alpha.env",
    "wategram", "keystore", "/etc/shadow", "/etc/gshadow", "/etc/sudoers",
    "/etc/ssh", "/etc/pam", "authorized_keys", "/home/masha/app",
    "169.254.169.254", "169.254.170.2", "metadata.google",
]
RED_PROGRAMS = {
    "reboot", "shutdown", "poweroff", "halt", "init", "telinit",
    "useradd", "userdel", "usermod", "groupadd", "groupdel", "passwd",
    "chpasswd", "visudo", "pwck", "grpck", "setcap", "chroot",
    "iptables", "nft", "ufw", "modprobe", "insmod", "rmmod", "sysctl",
    "mount", "umount", "fdisk", "parted", "mkfs", "dd", "shred",
    "apt", "apt-get", "dpkg", "snap", "yum", "dnf",
}
# systemctl system actions that are red; read-only ones green
SYSTEMCTL_RED = {"stop", "disable", "mask", "kill", "restart", "start",
                 "enable", "daemon-reload", "edit", "set-default", "isolate",
                 "poweroff", "reboot", "halt", "suspend", "hibernate"}
SYSTEMCTL_GREEN = {"status", "is-active", "is-enabled", "list-units",
                   "list-unit-files", "show", "cat", "list-timers"}
AMBER_PROGRAMS = {"crontab", "ssh", "scp", "sftp", "cloudflared", "ngrok",
                  "eval", "at", "batch", "loginctl"}
# shell builtins / wrappers to look through
WRAPPERS = {"env", "nice", "nohup", "timeout", "xargs", "stdbuf", "command",
            "builtin", "exec", "time", "setsid", "ionice", "chrt"}


def _segments(command: str):
    """Split compound command into simple segments (best effort)."""
    parts = re.split(r"(?:&&|\|\||;|\||&|\n)", command)
    return [p.strip() for p in parts if p.strip()]


def _tokens(segment: str):
    try:
        return shlex.split(segment, posix=True)
    except ValueError:
        return segment.split()


def _program(tokens):
    """Return (program, args) skipping env assignments and wrappers."""
    i = 0
    while i < len(tokens):
        t = tokens[i]
        if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", t):
            i += 1
            continue
        base = os.path.basename(t)
        if base in WRAPPERS:
            i += 1
            # skip wrapper flags/values crudely
            while i < len(tokens) and tokens[i].startswith("-"):
                i += 1
            if base == "timeout" and i < len(tokens):
                i += 1  # duration
            continue
        return base, tokens[i + 1:]
    return "", []


def classify(command: str):
    """Return (tier, reason). Highest tier across segments wins."""
    if not command or not command.strip():
        return RED, "empty command"
    low = command.lower()

    # protected references anywhere (paths, metadata, secrets) -> red
    for p in PROTECTED_PATHS:
        if p in low:
            return RED, f"references protected target: {p}"
    if re.search(r"\.env(?!\.example\b)\b", low):
        return RED, "secrets (.env) access via shell is blocked"
    if re.search(r"\b(bash|sh|zsh|python3?|perl|ruby|node)\b[^|]*\|\s*(bash|sh|zsh)\b", low):
        return AMBER, "piping into a shell"
    if re.search(r"base64\s+(-d|--decode)[^|]*\|\s*(bash|sh|zsh|python)", low):
        return AMBER, "decoded payload executed — cannot verify contents"
    if re.search(r"\b(curl|wget)\b[^|]*\|\s*(bash|sh|zsh|python)", low):
        return AMBER, "remote code execution"
    if "$(" in command or "`" in command:
        # command substitution: classify inner too
        for inner in re.findall(r"\$\(([^)]*)\)|`([^`]*)`", command):
            inner_cmd = inner[0] or inner[1]
            tier, reason = classify(inner_cmd)
            if tier == RED:
                return RED, f"substitution: {reason}"
            if tier == AMBER:
                return AMBER, f"substitution: {reason}"

    worst, worst_reason = GREEN, "ok"
    for seg in _segments(command):
        tier, reason = _classify_segment(seg)
        if tier == RED:
            return RED, reason
        if tier == AMBER and worst == GREEN:
            worst, worst_reason = AMBER, reason
    return worst, worst_reason


def _classify_segment(seg: str):
    tokens = _tokens(seg)
    if not tokens:
        return GREEN, "ok"
    # redirects to system paths
    for m in re.finditer(r">>?\s*(\S+)", seg):
        target = m.group(1).strip("'\"")
        if target.startswith(("/etc/", "/usr/", "/boot/", "/sys/", "/proc/", "/home/azureuser", "/home/masha/app")):
            return RED, f"redirect writes to {target}"
    prog, args = _program(tokens)
    argstr = " ".join(args)
    low_args = argstr.lower()

    if prog in RED_PROGRAMS:
        if prog in ("apt", "apt-get", "dpkg", "snap", "yum", "dnf"):
            return RED, "system package installs need sudo (not available); use pip --user / npm user installs"
        return RED, f"{prog} is a red-line action"
    if prog == "sudo":
        if re.match(r"systemctl\s+(restart|status)\s+masha(\.service)?\s*$", argstr.strip()):
            return AMBER, "restarting Masha herself"
        return RED, "sudo is not available except restarting masha"
    if prog == "systemctl":
        if "--user" in args:
            rest = [a for a in args if a != "--user"]
            action = rest[0] if rest else ""
            if action in ("enable", "disable") :
                return AMBER, "enabling/disabling a user service"
            return GREEN, "user service"
        action = next((a for a in args if not a.startswith("-")), "")
        unit = args[-1] if args else ""
        if action == "restart" and unit in ("masha", "masha.service"):
            return AMBER, "restarting Masha herself"
        if action in SYSTEMCTL_GREEN:
            return GREEN, "read-only systemctl"
        if action in SYSTEMCTL_RED or action:
            return RED, f"systemctl {action} on system services is a red line"
        return GREEN, "systemctl"
    if prog == "pm2":
        # System Node/PM2 in /opt: her daemon is ~/.pm2 (own apps only).
        # azureuser's daemon socket is inside his 700 home — unreachable.
        if re.search(r"PM2_HOME|/home/azureuser", argstr):
            return RED, "pm2 for azureuser's daemon is off-limits; use host_status"
        return GREEN, "pm2 (own daemon)"
    if prog in ("kill", "pkill", "killall"):
        if re.search(r"alpha|wategram|keystore|sshd|systemd", low_args):
            return RED, "killing a protected process"
        if "-1" in args or argstr.strip() in ("-9 -1", "-- -1"):
            return RED, "kill everything"
        return GREEN, "kill own process"
    if prog in AMBER_PROGRAMS:
        if prog == "loginctl":
            action = next((a for a in args if not a.startswith("-")), "")
            if action in ("list-sessions", "list-users", "show-session",
                          "show-user", "session-status", "user-status"):
                return GREEN, "read-only loginctl"
            return RED, "loginctl can affect sessions/auth"
        if prog == "ssh" and re.search(r"\b(oracle|nagato|azure)\b", low_args):
            return AMBER, "ssh to another host"
        return AMBER, f"{prog} needs owner approval"
    if prog == "git":
        sub = next((a for a in args if not a.startswith("-")), "")
        if sub == "push":
            return AMBER, "git push"
        if sub in ("config",) and "--global" in args:
            return AMBER, "global git config"
        return GREEN, "git"
    if prog == "rsync" and re.search(r"::|@[a-z0-9.-]+:", argstr):
        return AMBER, "rsync to a remote host"
    if prog in ("nc", "ncat", "socat", "netcat"):
        if re.search(r"(^|\s)-l|listen", argstr):
            return AMBER, "opening a listening socket"
        return GREEN, "netcat client"
    if prog in ("rm", "rmdir"):
        targets = [a for a in args if not a.startswith("-")]
        for t in targets:
            if t in ("/", "~", "/home/masha", "/home/masha/workspace",
                     "/home/masha/knowledge", "/home/masha/data", "/home/masha/stories"):
                return RED, f"deleting {t} wholesale"
            if t.startswith(("/etc", "/usr", "/home/azureuser", "/home/masha/app")):
                return RED, f"deleting under {t}"
        if any(a.startswith("-") and "r" in a for a in args) and targets and \
                not all(t.startswith(("/home/masha/workspace", "/home/masha/knowledge", "workspace", "./", ".")) or "/" not in t for t in targets):
            return AMBER, "recursive delete outside workspace"
        return GREEN, "delete in workspace"
    if prog in ("chmod", "chown", "chgrp", "setfacl"):
        if re.search(r"/etc|/home/azureuser|/home/masha/app|/usr", argstr):
            return RED, "permission change on protected path"
        return GREEN, "chmod own files"
    if prog in ("curl", "wget"):
        if re.search(r"169\.254\.|metadata", low_args):
            return RED, "cloud metadata endpoint"
        return GREEN, "http client"
    if prog in ("python", "python3", "node", "perl", "ruby", "bash", "sh"):
        # code execution is green inside walls; protected refs already caught above
        return GREEN, "code execution in workspace"
    return GREEN, "ok"


SECRET_PATTERNS = [
    (re.compile(r"\b\d{8,10}:[A-Za-z0-9_-]{30,}\b"), "<redacted-bot-token>"),
    (re.compile(r"\bgsk_[A-Za-z0-9]{20,}\b"), "<redacted-api-key>"),
    (re.compile(r"\b(sk|pk|whsec|ghp|github_pat)_[A-Za-z0-9_-]{16,}\b"), "<redacted-key>"),
    (re.compile(r"(?i)(api[_-]?key|token|secret|password)\s*[:=]\s*\S+"), r"\1=<redacted>"),
]


def redact(text: str) -> str:
    for pat, repl in SECRET_PATTERNS:
        text = pat.sub(repl, text)
    return text
