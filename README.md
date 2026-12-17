# homepulse

homepulse is a private health dashboard for one Linux machine, whether it runs on bare metal, a Raspberry Pi, a VM, or WSL2. It shows what changed since the previous hour, day, week, or month and can send phone alerts when a problem persists.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/overview-1440-dark.png">
  <img src="docs/screenshots/overview-1440-light.png" alt="Overview with eight live metrics, disk free space and CPU history compared with the previous hour">
</picture>

[Phone in light mode](docs/screenshots/overview-390-light.png) · [Phone in dark mode](docs/screenshots/overview-390-dark.png)

## Quick start

Use a regular login with Python 3.11 or newer and a working systemd user session. Keep the checkout in place because the service runs directly from it.

```sh
git clone https://github.com/DudeUnoob/homepulse.git
cd homepulse
bin/homepulse doctor
bin/homepulse on
```

Fix any **FAIL** lines first. Expect a warning about the inactive service before installation. Open [the local dashboard](http://127.0.0.1:8787). If Tailscale is signed in, `on` also tries to publish the dashboard privately on your tailnet. For local access only, run `bin/homepulse init` and set `tailscale = false` before the first `on`.

Upgrading from sysmon? Run `on` directly. It stops and disables the old unit and moves your settings and SQLite history. If both old and new directories exist, it stops for you to resolve the conflict.

### Set it up with your coding agent

Open this checkout in your agent and send this one line.

> read AGENTS.md and set up homepulse on this machine

The [setup guide](AGENTS.md) covers process selection, remote access, alerts, and verification.

## Features

- Select a metric to compare periods in a chart or table. Check availability across 30 days. Planned stops count as pauses.
- Inspect CPU, memory, swap, load, network traffic, disk I/O, and free space on each drive. On WSL, a mounted Windows C: gets its own card.
- Check process rankings, listening ports, failed units, journal errors, and the processes you choose to watch.
- Get a low-space alert below 10% free. It clears after 10 minutes at or above 11%. An open incident survives a restart without a duplicate notification.
- Switch the monitor off from the dashboard or terminal. Start it again from the terminal.

## Footprint

Measured on WSL2 with Python 3.14 after startup. Each row covers one 60-second run. CPU uses the change in systemd's `CPUUsageNSec`. Memory is the largest `MemoryCurrent` sample taken once a second.

| Workload | CPU, one core | Memory |
| --- | ---: | ---: |
| Idle, separate instance of the same unit | 0.057% | 18.3 MB |
| One live browser | 0.47% | 20.4 MB |

With no viewer, homepulse samples every 10 seconds and skips process rankings, ports, and sessions. An open dashboard gets one sample per second. The unit uses nice 19, idle I/O scheduling, a 5% CPU quota, a 48 MiB memory pressure threshold, and a 150 MiB hard cap. Package checks can briefly use more memory than the table shows.

A [60-day simulation](tests/simulate_storage.py) with three disks and one incident a day peaked at 950,688 bytes for SQLite and its write-ahead log. Storage varies with disk count, mount names, and alert volume.

## Remote access

**Anyone who can reach the dashboard can read command lines, IP addresses, and journal entries and turn monitoring off.** There is no login screen. Host validation limits accepted HTTP names. It cannot authenticate a client.

- **Tailscale, recommended for remote access.** Leave the loopback bind in place. [Install Tailscale](https://tailscale.com/download/linux), sign in, and restrict access to trusted devices in your tailnet policy. Run `bin/homepulse on` again. It uses [Serve](https://tailscale.com/kb/1312/serve) at the HTTPS root on port 443. Reserve that endpoint for homepulse. If setup fails, check `tailscale serve status`. Local access still works.
- **Localhost only.** Keep `bind = "127.0.0.1"` and set `tailscale = false`. For an occasional remote session, forward port 8787 over SSH.
- **Trusted LAN.** Set `tailscale = false`, bind to the machine's specific private IPv4 address, and add the exact IP or DNS names you open to `allowed_hosts`. Restrict the port with a firewall. LAN HTTP traffic is unencrypted.

> **Warning** `bind = "0.0.0.0"` listens on every IPv4 interface. This can expose sensitive data to untrusted networks. Never forward the dashboard port to the public internet.

## Configuration

`bin/homepulse init` creates `~/.config/homepulse/config.toml` without starting a service. On a running installation, run `bin/homepulse off` **before** editing so it can remove the old route. Then edit the file and run `bin/homepulse on`.

| Setting | Fresh install | Meaning |
| --- | --- | --- |
| `name` | System hostname | Name in the header. System still shows the hostname. |
| `bind` | `"127.0.0.1"` | IPv4 listen address |
| `port` | `8787` | HTTP port |
| `allowed_hosts` | `[]` | Additional Host names or IPv4 addresses, without schemes or ports |
| `tailscale` | `true` | Manage Serve when installed and signed in |
| `watched` | `[]` | Exact process names from `ps -eo comm`, such as `["sshd"]` |
| `disks` | Automatic | Replace discovery with a list of mounts. An empty list disables capacity cards. |
| `notifications` | `false` | Send ntfy alerts. Upgraded configs without this key retain the previous enabled behavior. |
| `ntfy_url` | `"https://ntfy.sh"` | Notification server |
| `ntfy_topic` | Generated once | Private subscription topic |

Discovery skips virtual filesystems, WSL internal mounts, duplicate devices, and disks smaller than 1 GiB. To choose mounts and labels yourself, add a top-level entry.

```toml
disks = [{mount = "/", label = "System"}, {mount = "/data", label = "Backups"}]
```

### Phone alerts via ntfy

Subscribe in the ntfy app using the topic in your private config. Treat it as a secret. Set `notifications = true` and restart as described above. You can point `ntfy_url` at your own server. The dashboard records alerts even when delivery is off. `bin/homepulse test-alert` explicitly sends a message even when automatic delivery is disabled.

## Controls and uninstall

| Command | Effect |
| --- | --- |
| `bin/homepulse doctor` | Check requirements and optional features. A failure returns a nonzero exit code. |
| `bin/homepulse on` | Install or refresh the user unit, enable startup, and start monitoring |
| `bin/homepulse status` | Show state, URLs, cumulative CPU time, and memory |
| `bin/homepulse logs` | Follow the user service journal |
| `bin/homepulse off` | Stop monitoring, disable startup, and remove the Serve route when online |
| `bin/homepulse uninstall` | Remove the unit and keep history and settings |
| `bin/homepulse uninstall --purge` | Permanently delete history and settings too |

If Tailscale was offline during shutdown, repeat `off` after reconnecting to remove the route.

## Privacy and retention

The last hour of live samples, process rankings, sessions, ports, and recent journal messages stay in memory. SQLite in `~/.local/share/homepulse/homepulse.db` keeps minute summaries for 48 hours, hourly summaries for 60 days, and events for 30 days. Open alerts persist until resolved. Alert details can include unit names, process names, and mount paths.

The browser gets this data directly from your machine. All scripts, fonts, and icons are local. There is no telemetry. Tailscale Serve makes the dashboard available to authorized tailnet clients. When you enable notifications, the ntfy server receives the topic, alert titles, and details.

## Requirements

- Linux with procfs, systemd user services, Bash, and Python 3.11+ with SQLite. Upgrading an old disk schema needs SQLite 3.35+.
- Git for cloning. There are no pip packages, JavaScript dependencies, or build steps.
- For startup without a login, enable linger. CPU and memory caps need delegated cgroup controllers. System logs need journal access. The doctor command checks these.
- `ss` and `who` supply ports and sessions. Package counts use APT where available. On WSL2, enable systemd and keep the distribution running.

See the [design](docs/design.md), [UI guide](docs/ui.md), and [contribution guide](CONTRIBUTING.md). homepulse uses the [MIT license](LICENSE). Geist and Geist Mono use the [SIL Open Font License](web/fonts/OFL.txt).
