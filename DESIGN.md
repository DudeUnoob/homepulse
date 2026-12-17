# sysmon: design

Goal: a private, always-available health dashboard for this WSL2 machine, reachable from the owner's
devices anywhere over Tailscale, that costs almost nothing to run and can be switched fully off at any moment.

## Machine facts (measured 2026-12-16)

- Ubuntu 26.04 in WSL2 on a Windows laptop. 8 cores, 5.7 GiB RAM, 2 GiB swap. Python 3.14 at /usr/bin/python3.
- systemd user manager runs, linger is on, cgroup controllers `cpu memory pids` are delegated to the user. No sudo needed for the app.
- User is in group `adm`, so `journalctl` (system journal) is readable without sudo.
- Disks that matter: `/` (WSL ext4 vhdx, 1 TB virtual) and `/mnt/c` (Windows C:, 238 GB, 88% full). Ignore tmpfs, `none`, `drivers`, `/usr/lib/wsl/*`, `/mnt/wslg/*`, `/init`, `/usr/src/*`.
- Processes worth watching today: `t3`, `nginx`, `tailscaled`. No hardware sensors in WSL (thermal zones may exist but report nothing useful; show "unavailable" gracefully).

## Hard constraints

1. **Zero third-party dependencies.** Python stdlib only (http.server, sqlite3, tomllib, urllib, subprocess, threading). Frontend is plain HTML/CSS/JS with hand-drawn canvas or SVG charts, no CDN.
2. **Tiny footprint.** Target under 0.5% of one core averaged and under 60 MB RSS. Enforced by the unit: `CPUQuota=5%`, `MemoryMax=150M`, `Nice=19`, `IOSchedulingClass=idle`.
3. **Binds 127.0.0.1:8787 only.** Tailscale Serve is the only way in. Never bind 0.0.0.0.
4. **Read-only**, with exactly one exception: the "Turn off" action (below).
5. **Off means off.** After `sysmon off`: no sysmon process, unit disabled (won't start on boot), Tailscale Serve entry removed, so the URL serves nothing. `sysmon on` restores everything. Both are idempotent: running either twice, or after a crash at any point, converges to the same state (derive each step from current state, not from what a previous run meant to do).

## Lifecycle: the off switch

Two states, owned by systemd, not by app code: **ON** (unit enabled + active, serve entry present) and **OFF** (unit disabled + inactive, serve entry absent).

`bin/sysmon` (bash) is the single control surface:

| command | effect |
|---|---|
| `sysmon on` | write/refresh `~/.config/systemd/user/sysmon.service` from `systemd/sysmon.service` (absolute repo path substituted), create config if missing, `systemctl --user daemon-reload`, `systemctl --user enable --now sysmon`, then if `tailscale` is on PATH: `tailscale serve --bg --https=443 http://127.0.0.1:8787`. Print the URL (`tailscale status --json` → `.Self.DNSName`, trailing dot stripped). |
| `sysmon off` | `tailscale serve --https=443 off` (ignore "not found"), `systemctl --user disable --now sysmon`. |
| `sysmon status` | ON/OFF, URL, unit's live CPU and memory (`systemctl --user show sysmon -p MemoryCurrent -p CPUUsageNSec`), ntfy topic. |
| `sysmon logs` | `journalctl --user -u sysmon -n 100 -f`. |
| `sysmon uninstall` | `off`, remove the unit file. Keep data unless `--purge` (then remove data and config dirs). |

Tailscale steps must be skipped with a clear note (not fail) when `tailscale` is absent or not logged in, so the app works on localhost before Tailscale exists. Assume the operator has run `sudo tailscale set --operator=$USER`, so no sudo in this script.

Dashboard "Turn off" button: `POST /api/off`. Requires header `X-Sysmon-Action: off` (custom header forces a CORS preflight, so a cross-site form cannot trigger it) and a confirm dialog in the UI. The handler runs `systemd-run --user --collect --no-block <repo>/bin/sysmon off` so the off command lives outside the service's own cgroup and isn't killed when the service stops. Respond 202 first. The page then shows "Monitor is off. Run `sysmon on` in a terminal to turn it back on." There is deliberately no remote "on".

## Data shapes

```
Sample          one tick: {ts, cpu:{total, per_core[], iowait, steal}, load:[1,5,15],
                 mem:{total, available, used, cached, buffers, swap_total, swap_used},
                 psi:{cpu, memory, io} (avg10 "some", null if unsupported),
                 disks:[{mount, label, total, used, free}],          # "/" as "Linux", "/mnt/c" as "Windows C:"
                 diskio:[{dev, read_bps, write_bps}],                 # whole devices from /proc/diskstats
                 net:[{iface, rx_bps, tx_bps, rx_err, tx_err, drops}],
                 self:{cpu_pct, rss}}                                 # sysmon's own cost, shown on the page
Snapshot (slow) {procs_top_cpu[10], procs_top_mem[10] (pid, name, user, cpu_pct, rss, full cmdline),
                 listening:[{proto, addr, port, process}], sessions[], failed_units:{system[], user[]},
                 watched:[{name, up, pid, since}], apt_upgradable:int|null, info:{hostname, kernel, os,
                 cpu_model, ips, tailscale_ip, boot_time, uptime_s}}
```

**Collectors are a registry**, not a chain of ifs: a table of `Collector(name, interval_viewing, interval_idle, fn)`. One scheduler thread runs each when due. `interval_idle = None` means "only while a viewer is connected".

| collector | viewing | idle |
|---|---|---|
| fast sample (cpu, mem, psi, disk io, net, self) | 1 s | 10 s |
| disk space | 5 s | 60 s |
| processes top-N | 3 s | none |
| listening ports, sessions | 10 s | none |
| failed units, watched processes | 15 s | 30 s |
| apt upgradable (`/usr/lib/update-notifier/apt-check` stderr `a;b`, else count `apt list --upgradable`) | 6 h | 6 h |
| journal errors | streamed: one long-lived `journalctl -f -p err -o json -n 50` subprocess, keep last 200 in a deque | same |

"Viewer connected" = at least one open SSE stream. CPU% and rates are deltas between consecutive reads, so keep prior counters per collector.

## Storage (v2: tiered, bounded)

SQLite at `~/.local/share/sysmon/sysmon.db`, WAL mode with `PRAGMA journal_size_limit = 1048576`.
Target steady state: about 0.5 MB in total, flat, whatever the uptime.

- Live samples: in-memory ring buffer only (last 1 h). Never written to disk per sample.
- `minutes(ts INTEGER PRIMARY KEY, <FIELDS>)`: one row per minute. **Kept 48 h** (24h view plus its previous period).
- `hours(ts INTEGER PRIMARY KEY, <FIELDS>, up_min, down_min, paused_min)`: one row per complete hour, rolled up from
  `minutes` (means; `cpu_max` is the max of maxes). `up_min` = minute rows in the hour; each missing minute is
  `paused` if the last `start`/`stop` event before it is `stop`, else `down`; minutes before the first-ever sample count
  as neither. **Kept 60 days** (30d view plus its previous period).
- Rollup is idempotent and catches up: on every minute flush and at startup, every complete hour after the newest
  `hours` row (bounded to 60 days back) is computed from what exists and written with `INSERT OR REPLACE`.
  A laptop that was off for two days gets its hours filled as down/paused on the next start.
- Writing a minute into an existing hour rebuilds that hour in the same transaction.
  Hourly pruning drops rolled-up minutes after 48 hours and all minutes after 60 days.
  It then runs `PRAGMA wal_checkpoint(TRUNCATE)`.
- `events(ts, kind, detail)`: kinds `start`, `stop`, `alert_fire`, `alert_resolve`, `oom`. **Kept 30 days.**
- `open_alerts(id PRIMARY KEY, title, detail, since)`: the firing set, written on fire and deleted on resolve, so it
  survives restarts and events pruning (an alert firing for 40 days must not re-notify after a restart).
- History reads: `1h` from the ring; `24h` from `minutes`; `7d` and `30d` from `hours` plus the current partial hour
  rolled from `minutes`. Previous periods use the tiers in the HTTP section.
- Uptime summary reads only the 48 h of minutes plus `hours`; nothing scans a whole table per request.

## Uptime model

A minute is **up** if a `minutes` row exists. A gap is a run of missing minutes. Classify each gap by the event before it:
**paused** if the last event before the gap is `stop` (owner turned it off; excluded from uptime %), otherwise **down**
(laptop slept, WSL shut down, crash). Uptime % for 24 h / 7 d / 30 d = up / (up + down), over the time since the first row.
Also show current monitor uptime, WSL VM uptime (`/proc/uptime`), and a 7-day strip with up/down/paused segments.

## Alerts

Rules are a table: `Rule(id, title, check(state) -> (bool, detail), for_seconds, clear(state) -> bool, clear_seconds, severity)`.
State machine per rule: **ok → pending → firing → clearing → ok**. Enter firing after the condition holds `for_seconds`.
Hysteresis: a firing rule only starts clearing when `clear(state)` is true (a stricter threshold than the fire one), and only
resolves after that has held `clear_seconds` (default 600). If the fire condition returns while clearing, it goes straight
back to firing with no event and no notification. Events and notifications happen only on entering firing and on resolving.
One-shot rules (`oom`, `back_online`) fire and resolve in the same evaluation.

| id | condition | for |
|---|---|---|
| c_drive_low | Windows C: free < 10% (clears at ≥ 11%) | 0 |
| root_low | Linux / free < 10% (clears at ≥ 11%) | 0 |
| mem_high | available < 10% of total (clears at > 12%) | 300 s |
| swap_high | swap used > 80% (clears at < 75%) | 300 s |
| cpu_high | cpu total > 95% (clears at < 90%) | 600 s |
| failed_units | any failed system or user unit | 60 s |
| watched_down | a watched process not running | 60 s |
| oom | `/proc/vmstat` `oom_kill` increased | one-shot |
| back_online | on start, last gap was classified down and > 2 min | one-shot |

Notifications: POST to `{ntfy_url}/{ntfy_topic}` with `Title`, `Priority` (high for firing, default for resolve), `Tags` headers via urllib, 5 s timeout, failures logged and never fatal. Firing alerts also show as a banner on the dashboard.

## Config

`~/.config/sysmon/config.toml`, created by `sysmon on` if missing:

```toml
port = 8787
ntfy_url = "https://ntfy.sh"
ntfy_topic = "sysmon-<24 random url-safe chars>"   # generated once
watched = ["t3", "nginx", "tailscaled"]
```

## HTTP

Every request requires a single `Host` header. The server ignores the port and accepts
`localhost`, `127.0.0.1`, the laptop's tailnet DNS name and names in the optional
`allowed_hosts` array in `~/.config/sysmon/config.toml`. At startup the server reads
`Self.DNSName` from `tailscale status --json` with a three-second timeout and strips
the trailing dot. If discovery fails, the other names still work.
The server rejects other hosts with HTTP 421 and an empty body.

- `GET /`: dashboard (static from `web/`).
- `GET /api/state` returns the latest sample, snapshot, alerts, uptime, recent errors and
  `oom_kills`, the kernel count since boot. Each open alert has a `phase` of `firing` or
  `clearing`. Only firing alerts count toward the issue total.
  `uptime.days` lists the last 30 laptop-local dates in order, oldest first.
  Each entry includes `date` (YYYY-MM-DD), `day` (local midnight in Unix seconds)
  and minutes `up`, `down` and `paused`.
- `GET /api/history?range=1h|24h|7d|30d[&period=previous]` returns points in time order.
  The live `1h` view groups up to four ring samples. Its previous period reads individual
  `minutes` rows. Both `24h` periods group `minutes` in two-minute buckets.
  Both `7d` and `30d` read complete `hours` from hour-aligned windows.
  The current view also includes the partial hour from minutes and the live batch.
  Previous periods end at the current window's start and shift timestamps forward for comparison.
- `GET /api/stream`: Server-Sent Events, one `sample` event per fast tick, `snapshot` events when slow collectors refresh, `alert` events on transitions. Its open/close drives "viewer connected".
- `POST /api/off`: see lifecycle.

## Dashboard

Single page, dark and light via `prefers-color-scheme`, works at phone width (it'll mostly be opened from a phone).
Top: hostname, overall status pill (green ok / amber pending / red firing), monitor uptime, WSL uptime, uptime % (24 h/7 d/30 d).
Then tiles with a sparkline each: CPU, memory, swap, load, Linux disk, **Windows C:** (make this prominent, it's the real risk), network, disk I/O, PSI.
Then: time-range switcher with charts, top processes (CPU / memory tabs, full cmdline), watched services, failed units,
recent journal errors (filterable), listening ports, sessions, pending apt updates, system info, uptime strip, alert history,
the monitor's own CPU/RAM cost, and a quiet "Turn off monitor" button in the footer.
Units humanized (GiB, MB/s). Numbers in tabular figures. No external fonts.

## Layout

```
bin/sysmon               bash control CLI (on/off/status/logs/uninstall)
systemd/sysmon.service   unit template (Type=simple, Restart=on-failure, caps above, ExecStart=/usr/bin/python3 -m sysmon)
sysmon/__main__.py       entry: load config, open store, start collectors, alert loop, HTTP server; SIGTERM -> write stop event, exit 0
sysmon/collect.py        /proc and /sys readers + collector registry + scheduler
sysmon/store.py          ring buffer, sqlite minutes/events, uptime math
sysmon/alerts.py         rule table + state machine + ntfy
sysmon/server.py         ThreadingHTTPServer, routes, SSE fan-out
web/index.html, web/app.js, web/style.css
tests/                   unittest: parsers on fixture text, alert state machine, uptime gap classification, minute aggregation
README.md                what it is, on/off, the URL, cost, how to subscribe to alerts
```
