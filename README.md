# Masha v2

Telegram assistant bot: business-mode replies inside the owner's account,
plus a private owner-mode agent with tools. Runs on a small VPS as a
low-privilege `masha` user under systemd.

> v1 (single-file `masha.py`, `instructions.md`) is retained in history/root
> for reference. v2 lives in `app/`.

## Architecture

Three paths, hard walls between them:

| Path | Who | Model | Tools/files |
|---|---|---|---|
| Business | People messaging the owner | small/fast | none — scoped replies only |
| Owner | Owner's Telegram ID only | strong, tool-calling | shell, web, files, jobs |
| API | Owner's other agent (bearer token) | strong | same policy tiers |
| Stranger | Anyone else | none | static one-liner |

- **Business scope gate**: a classifier decides if a message is meant for the
  owner (greetings, enquiries, follow-ups, urgent) or off-scope
  (homework/research/general questions → polite decline). Urgent messages
  escalate to the owner. Rate-limited, debounced. No tools, no private
  knowledge in this path.
- **Owner agent**: hybrid knowledge — persona files, SQLite FTS5 search over
  `~/knowledge` + `~/workspace`, web search (Bing HTML default;
  `SEARCH_PROVIDER`/`SEARCH_API_KEY` swap in Brave/Tavily), SSRF-guarded
  fetch, notes, rolling memory summaries.
- **Shell with policy tiers**: green runs immediately, amber needs the
  owner's Telegram tap (tunnels, crontab, git push, ssh out, service
  enable), red is hard-denied (other services' files/credentials, auth,
  system services, reboot, cloud metadata). Policy is accident prevention;
  the real boundary is OS permissions.
- **OS walls**: separate user, no general sudo, app/policy code root-owned
  read-only to her, other users' homes 700, metadata IP dropped by nftables
  for her uid, polkit allows only restarting her own unit. systemd sandbox:
  `MemoryMax`, `CPUQuota`, `ProtectSystem=strict`, `NoNewPrivileges`.
- **Scheduled tasks**: own scheduler + SQLite (not system cron), types
  reminder/command/agent/story, explicit timezone, missed-run policy,
  idempotent run records. Story posting is two cron jobs.
- **API**: aiohttp, binds Tailscale IP + localhost only, bearer token,
  rate-limited. `POST /api/chat`, `GET /api/history`, `GET /api/status`,
  `POST /api/notify`, `GET /api/business/recent` (read-only; no endpoint
  speaks into business chats).
- **Telegram formatting**: markdown → Telegram HTML (bold/code/links,
  tables → key:value lines or aligned `<pre>`), plain-text fallback.

Limits by design: no system package installs (user-level pip/npm only),
no email/account connectors.

## Layout

```
app/run.py            entrypoint
app/masha/            bot, agent, business, tools, policy, scheduler,
                      stories, search, knowledge, api, tgformat, db, config
app/persona/          business/owner/story prompts + public facts
deploy/masha.service  systemd unit
tests/                policy, scheduler, search, tgformat, harness
env.example           placeholders only — real .env never committed
```

Runtime state (never in git): `.env`, `data/memory.db`, `stories/`,
`knowledge/`, `workspace/`.

## Deploy

```bash
# 1. user + walls (as root/sudo)
useradd -m -s /bin/bash masha && passwd -l masha
mkdir -p /home/masha/{app,data,workspace,knowledge,stories/posted}
chown -R masha:masha /home/masha/{data,workspace,knowledge,stories}
chmod 700 /home/masha/data
loginctl enable-linger masha
# block cloud metadata for her uid (nftables, persisted via a oneshot unit):
#   table inet masha_guard { chain output { type filter hook output
#     priority 0; meta skuid <uid> ip daddr 169.254.169.254 drop } }
# polkit: allow masha to restart only masha.service

# 2. code + venv (root-owned, read-only to masha)
rsync -a app/ /home/masha/app/ && chown -R root:root /home/masha/app
python3 -m venv /home/masha/venv
/home/masha/venv/bin/pip install -r /home/masha/app/requirements.txt
chown -R root:root /home/masha/venv

# 3. secrets + unit
cp env.example /home/masha/.env   # fill in, chmod 600, chown masha
install -m644 deploy/masha.service /etc/systemd/system/
systemctl daemon-reload && systemctl enable --now masha
journalctl -u masha -f
```

Set `MASHA_API_BIND` to the host's Tailscale IP to expose the API to the
tailnet; default is localhost only.

## Rollback

Stop the unit (`systemctl stop masha`) and start the previous copy
(e.g. the v1 bot under PM2 on its old host). State is portable:
`app/` + `data/memory.db` + `stories/` + `.env`.
