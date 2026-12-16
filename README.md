# sysmon

A private health dashboard for one WSL2 machine. The service runs on the system Python 3.14 standard library. It needs a systemd user manager and no package installation.

## Start and stop

Run `bin/sysmon on` from this checkout. Open http://127.0.0.1:8787 locally. Keep the checkout in place because the installed unit runs from here. Add the checkout's bin directory to PATH to use `sysmon` anywhere.

If Tailscale is signed in and your user can manage Serve, the command prints a private HTTPS URL for your tailnet. Run `bin/sysmon on` again after signing in. This monitor assumes exclusive use of Serve on HTTPS port 443. Restrict access to your own devices in your tailnet policy. Anyone who can reach the dashboard can see full command lines and journal messages and turn monitoring off. WSL and the laptop must be awake.

Run `bin/sysmon off` to remove the Serve route and disable and stop the service. The dashboard footer asks for confirmation and runs the same command. Start it again from a terminal. If Tailscale was offline during shutdown, run off again once connected to clean up its route.

- `bin/sysmon status` shows the URL, cumulative CPU time, current memory and private topic.
- `bin/sysmon logs` follows service logs.
- `bin/sysmon uninstall` removes the unit and preserves history and configuration. Adding `--purge` permanently deletes both.

## Alerts

Subscribe in the ntfy app using the topic from `bin/sysmon status`. Treat the random topic as a secret. By default ntfy.sh receives alert titles and details, including affected process or unit names. Set a different ntfy_url in `~/.config/sysmon/config.toml` for a private server. Set `notifications = false` to keep alerts local. Restart with off and on after changing the file.

`bin/sysmon test-alert` explicitly sends one test notification even if automatic delivery is muted. The dashboard shows active alerts and transition history independently of delivery.

## Cost and history

With no viewer the monitor samples every ten seconds and skips process rankings, ports and sessions. An open page switches sampling to once per second. Systemd limits the unit to 5% of one core and 150 MiB, with idle disk scheduling and nice 19. The six-hour package check can use additional memory briefly within that cap.

The 1h view shows available live samples from a volatile 15-minute buffer. Longer ranges use minute summaries retained for 30 days in `~/.local/share/sysmon/sysmon.db`. Availability excludes gaps after a graceful stop. Other missing minutes count as downtime. Recording begins with the first observed minute.

Run `python3 -m unittest discover -s tests` to exercise parsers, alert requests and transitions, aggregation, gap accounting and loopback HTTP routes.
