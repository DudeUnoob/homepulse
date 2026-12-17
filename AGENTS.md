# Set up homepulse on this machine

Work from the checkout root as the person who will run the dashboard. Use their login session. Keep this checkout in a permanent location on the Linux filesystem.

## Protect the machine

- Confirm with the person before **every** sudo command. Have them run privileged commands and complete interactive logins themselves.
- Never set `bind = "0.0.0.0"` without explicit approval. Never open a firewall port or expose the dashboard publicly as part of setup.
- Never print the ntfy topic into shared logs. Do not dump the config, the state response, process command lines, or journal content into chat.
- Do not send a test notification unless asked. Do not replace an existing Serve route or delete old data without permission.

## 1. Check the session

```sh
id -u
python3 --version
bin/homepulse doctor
```

If the UID is zero, switch to the intended regular login. Fix each FAIL and rerun doctor. Require Linux, Python 3.11+, a systemd user session, and an available port. Expect the service warning before installation. Treat missing Tailscale as optional.

For startup after logout, recommend that the person run `sudo loginctl enable-linger $USER`. If journal access is missing, explain that group membership grants access to system logs. With approval, have them run `sudo usermod -aG systemd-journal "$USER"` and log in again. If delegation is missing, follow doctor's systemd override instructions with the administrator. Tell the person if caps cannot be enforced.

## 2. Ask for three choices

Inspect service and process names locally. Use only names in suggestions.

```sh
systemctl list-units --type=service --state=running --no-pager --no-legend
systemctl --user list-units --type=service --state=running --no-pager --no-legend
ss -lntupH
ps -eo comm= | sort -u
```

1. Which always-running services should homepulse watch? Suggest likely servers from the running units and listening processes. Match their exact Linux process names against `ps`, without `.service`. Recommend keeping the existing list or `[]` for a fresh install until they choose.
2. Who should reach the dashboard? Recommend localhost only by default and Tailscale for remote use. Offer a restricted private LAN only if they need it.
3. Do they want ntfy phone alerts? Recommend local alerts only on a fresh install. Explain that ntfy receives the topic and alert details. Preserve existing choices on upgrades.

## 3. Prepare the configuration

For a fresh install, run `bin/homepulse init`. This creates a private file and a random topic without contacting systemd. If an existing homepulse service needs changes, run `bin/homepulse off` before editing.

If `~/.config/sysmon` or `~/.local/share/sysmon` exists, skip init. Back up the old database first if present.

```sh
python3 - <<'PY'
import sqlite3
import tempfile
from pathlib import Path
source = Path.home()/'.local/share/sysmon/sysmon.db'
if source.is_file():
    backup = Path(tempfile.mkdtemp())/'backup.db'
    with sqlite3.connect(source) as src, sqlite3.connect(backup) as dst:
        src.backup(dst)
        assert dst.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
    print(backup)
PY
```

On upgrade, edit the existing config in its original location before the first `on` if the person wants changes. Keep its topic and watched list unless asked to change them. If old and new directories coexist, stop and ask which installation to keep. Never merge live SQLite files by hand.

Edit `~/.config/homepulse/config.toml` with a targeted editor. Replace existing keys once. Add missing keys at the top level. Preserve the generated topic. Use TOML strings in double quotes and lowercase booleans.

```toml
bind = "127.0.0.1"
port = 8787
allowed_hosts = []
tailscale = false
watched = []
notifications = false
```

- For watched processes, set an array such as `watched = ["sshd"]` only for confirmed names.
- For Tailscale, keep loopback and set `tailscale = true`. Have the person follow the [Linux install instructions](https://tailscale.com/download/linux) for their distribution, approve any sudo steps, and sign in with `sudo tailscale up`. If needed, ask them to authorize this account with `sudo tailscale set --operator="$USER"`. Check `tailscale serve status` privately. Reserve the HTTPS root on port 443 and follow the Serve enablement link if prompted.
- For LAN, keep Tailscale off. Bind to the specific private IPv4 address they chose. Add the exact address and any approved DNS name to `allowed_hosts`. Explain that anyone reaching the port can read sensitive information and stop the service.
- For ntfy, set `notifications = true` and confirm the server in `ntfy_url`. Tell the person to open the config privately and subscribe to the generated topic on their phone.

Validate syntax without echoing values. Use the old path instead if migration is pending.

```sh
python3 -c 'import pathlib,tomllib; tomllib.loads((pathlib.Path.home()/".config/homepulse/config.toml").read_text())'
```

## 4. Start and verify

```sh
bin/homepulse on
bin/homepulse doctor
systemctl --user is-enabled homepulse
systemctl --user is-active homepulse
curl -s 127.0.0.1:8787/api/state | python3 -c 'import json,sys; s=json.load(sys.stdin)["sample"]; assert s["ts"] and s["mem"]["total"]; print("Sample OK")'
```

Allow a few seconds for the first sample. Substitute the configured address and port for a LAN or custom install. For a LAN DNS name, use the allowed name in the URL. Verify that doctor exits zero, the service is enabled and active, and the sample check succeeds. Explain any remaining warnings.

Open the printed URL in a browser. Confirm **Live**, the expected disk cards, and a changing metric. For Tailscale, also check the private HTTPS URL from an authorized device. Report the result and any limitations privately. Leave monitoring on.

## Troubleshooting

- If the user bus is missing, run `systemctl --user status` in a regular login. On WSL2, enable systemd in the distribution and have the person restart it first.
- If the port is busy, inspect `ss -lntp`. Choose a free port in the config. Leave unrelated listeners alone.
- For a startup error, inspect `bin/homepulse logs` locally. Check TOML, permissions, and whether the checkout moved. Rerun `bin/homepulse on` from the correct location.
- For HTTP 421, check the Host name against `allowed_hosts`. Add only the intended name and restart. For missing HTTPS, check login, tailnet policy, Serve permissions, and port 443.
- To change settings later, use `bin/homepulse off`, edit the file, and run `bin/homepulse on`.

## Stop or remove

Run `bin/homepulse off` to stop monitoring and disable startup. If Tailscale is offline, repeat the command after reconnecting. Run `bin/homepulse uninstall` to remove the user unit and retain settings and history. Only run `bin/homepulse uninstall --purge` after explicit confirmation to permanently delete both.
