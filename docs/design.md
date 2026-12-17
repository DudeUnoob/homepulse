# homepulse design

Monitor your machine with a Python standard library service and a static dashboard. Linux hosts include bare metal, virtual machines, Raspberry Pi and WSL2. The service runs in a systemd user session. The unit caps CPU at 5% of one core and memory at 150 MiB. It starts reclaiming memory at 48 MiB, uses nice 19 and schedules disk I/O at idle priority.

## Lifecycle

`bin/homepulse` runs `homepulse.cli`. The init command creates a private configuration. The on command migrates an existing sysmon user installation, writes the unit with the checkout and interpreter paths, reloads systemd, enables the unit and starts it. It configures HTTPS on port 443 if Tailscale is enabled and signed in. The off command disables and stops the unit and removes its Serve route. Uninstall preserves configuration and data unless you pass `--purge`.

Dashboard "Turn off" button: `POST /api/off`. Requires header `X-Homepulse-Action: off` (custom header forces a CORS preflight, so a cross-site form cannot trigger it) and a confirm dialog in the UI. The handler runs `systemd-run --user --collect --no-block <repo>/bin/homepulse off` so the off command lives outside the service's own cgroup and isn't killed when the service stops. Respond 202 first. The page then shows "Monitor is off. Run `homepulse on` in a terminal to turn it back on." There is deliberately no remote "on".

## Data shapes

```
Sample          one tick: {ts, cpu:{total, per_core[], iowait, steal}, load:[1,5,15],
                 mem:{total, available, used, cached, buffers, swap_total, swap_used},
                 psi:{cpu, memory, io} (avg10 "some", null if unsupported),
                 disks:[{mount, label, total, used, free}],          # one record per monitored device
                 diskio:[{dev, read_bps, write_bps}],                 # whole devices from /proc/diskstats
                 net:[{iface, rx_bps, tx_bps, rx_err, tx_err, drops}],
                 self:{cpu_pct, rss}}                                 # homepulse's own cost, shown on the page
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

SQLite at `~/.local/share/homepulse/homepulse.db`, WAL mode. SQLite checkpoints after 10 pages and limits the reused journal to 64 KiB.

- Live samples: in-memory ring buffer only (last 1 h). Never written to disk per sample.
- `minutes(ts INTEGER PRIMARY KEY, <FIELDS>)`: one row per minute. **Kept 48 h** (24h view plus its previous period).
- `hours(ts INTEGER PRIMARY KEY, <FIELDS>, up_min, down_min, paused_min)`: one row per complete hour, rolled up from
  `minutes` (means; `cpu_max` is the max of maxes). `up_min` = minute rows in the hour; each missing minute is
  `paused` if the last `start`/`stop` event before it is `stop`, else `down`; minutes before the first-ever sample count
  as neither. **Kept 60 days** (30d view plus its previous period).
- Rollup is idempotent and catches up: on every minute flush and at startup, every complete hour after the newest
  `hours` row (bounded to 60 days back) is computed from what exists and written with `INSERT OR REPLACE`.
  A machine that was off for two days gets its hours filled as down/paused on the next start.
- Writing a minute into an existing hour rebuilds that hour in the same transaction.
  Hourly pruning drops rolled-up minutes after 48 hours and all minutes after 60 days.
  It then runs `PRAGMA wal_checkpoint(TRUNCATE)`.
- `disk_minutes(ts, mount, free, total)` and `disk_hours(ts, mount, free, total)` use the same windows. Schema version 3 moves old free-space columns into these tables and converts open disk alert IDs in one transaction. Historical totals are unknown until the first new sample. The UI uses the current capacity for those points.
- `events(ts, kind, detail)`: kinds `start`, `stop`, `alert_fire`, `alert_resolve`, `oom`. **Kept 30 days.**
- `open_alerts(id PRIMARY KEY, title, detail, since)`: the firing set, written on fire and deleted on resolve, so it
  survives restarts and events pruning (an alert firing for 40 days must not re-notify after a restart).
- History reads: `1h` from the ring; `24h` from `minutes`; `7d` and `30d` from `hours` plus the current partial hour
  rolled from `minutes`. Previous periods use the tiers in the HTTP section.
- Uptime summary reads only the 48 h of minutes plus `hours`; nothing scans a whole table per request.

## Uptime model

A minute is **up** if a `minutes` row exists. A gap is a run of missing minutes. Classify each gap by the event before it:
**paused** if the last event before the gap is `stop` (owner turned it off; excluded from uptime %), otherwise **down**
(machine slept, WSL shut down, crash). Uptime % for 24 h / 7 d / 30 d = up / (up + down), over the time since the first row.
Also show current monitor uptime, system uptime (`/proc/uptime`), and a 7-day strip with up/down/paused segments.

## Alerts

Rules are a table: `Rule(id, title, check(state) -> (bool, detail), for_seconds, clear(state) -> bool, clear_seconds, severity)`.
State machine per rule: **ok → pending → firing → clearing → ok**. Enter firing after the condition holds `for_seconds`.
Hysteresis: a firing rule only starts clearing when `clear(state)` is true (a stricter threshold than the fire one), and only
resolves after that has held `clear_seconds` (default 600). If the fire condition returns while clearing, it goes straight
back to firing with no event and no notification. Events and notifications happen only on entering firing and on resolving.
One-shot rules (`oom`, `back_online`) fire and resolve in the same evaluation.

| id | condition | for |
|---|---|---|
| `disk_low:<mount>` | free < 10% on that mount (clears at ≥ 11%) | 0 |
| mem_high | available < 10% of total (clears at > 12%) | 300 s |
| swap_high | swap used > 80% (clears at < 75%) | 300 s |
| cpu_high | cpu total > 95% (clears at < 90%) | 600 s |
| failed_units | any failed system or user unit | 60 s |
| watched_down | a watched process not running | 60 s |
| oom | `/proc/vmstat` `oom_kill` increased | one-shot |
| back_online | on start, last gap was classified down and > 2 min | one-shot |

Notifications: POST to `{ntfy_url}/{ntfy_topic}` with `Title`, `Priority` (high for firing, default for resolve), `Tags` headers via urllib, 5 s timeout, failures logged and never fatal. Firing alerts also show as a banner on the dashboard.

## Disk discovery

Read `/proc/self/mounts` and decode octal escapes. Ignore virtual filesystems, WSL internal mounts and devices smaller than 1 GiB. Use the first mount of each device. On WSL, label `/mnt/c` as Windows C: when mounted. The optional `disks` array replaces automatic discovery. See the [configuration reference](../README.md#configuration).

## HTTP

Every request requires a single `Host` header. The server ignores the port and accepts
`localhost`, `127.0.0.1`, the machine's tailnet DNS name and names in the optional
`allowed_hosts` array in `~/.config/homepulse/config.toml`. At startup the server reads
`Self.DNSName` from `tailscale status --json` with a three-second timeout and strips
the trailing dot. If discovery fails, the other names still work.
The server rejects other hosts with HTTP 421 and an empty body.

- `GET /`: dashboard (static from `web/`).
- `GET /api/state` returns the latest sample, snapshot, alerts, uptime, recent errors and
  `oom_kills`, the kernel count since boot. Each open alert has a `phase` of `firing` or
  `clearing`. Only firing alerts count toward the issue total.
  `uptime.days` lists the last 30 machine-local dates in order, oldest first.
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

See the [dashboard design](ui.md) for chart behavior and responsive layouts.
