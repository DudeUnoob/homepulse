"""Install and control the user service without elevated privileges."""

import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG = Path.home()/'.config/homepulse/config.toml'
DATA = Path.home()/'.local/share/homepulse'
UNIT = Path.home()/'.config/systemd/user/homepulse.service'


def probe(*args):
    try:
        return subprocess.check_output(args,text=True,stderr=subprocess.DEVNULL,timeout=5).strip()
    except (OSError,subprocess.SubprocessError):
        return None


def systemctl(*args):
    subprocess.run(['systemctl','--user',*args],check=True)


def migrate():
    paths = [(p.with_name('sysmon'),p) for p in (CONFIG.parent,DATA)]
    unit = UNIT.with_name('sysmon.service')
    if not any(old.exists() for old,_ in paths) and not (DATA/'sysmon.db').exists():
        if not unit.exists() or '-m sysmon' not in unit.read_text():
            return
    for old,new in paths:
        if old.exists() and new.exists():
            sys.exit(f'Both {old} and {new} exist. Move one aside before retrying.')
    if unit.exists() or probe('systemctl','--user','is-active','sysmon')=='active':
        systemctl('disable','--now','sysmon')
    for old,new in paths:
        if old.exists():
            old.rename(new)
    files = [(DATA/('sysmon.db'+suffix),DATA/('homepulse.db'+suffix))
             for suffix in ('-wal','-shm','')]
    for old,new in files:
        if old.exists() and new.exists():
            sys.exit(f'Cannot migrate {old}. Destination {new} already exists.')
    for old,new in files:
        if old.exists():
            old.rename(new)
    unit.unlink(missing_ok=True)


def init():
    if CONFIG.exists():
        return
    if CONFIG.parent.with_name('sysmon').exists():
        sys.exit('Run bin/homepulse on to migrate the existing configuration.')
    CONFIG.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    temp = CONFIG.with_suffix('.new')
    temp.write_text(f'''port = 8787
bind = "127.0.0.1"
allowed_hosts = []
tailscale = true
watched = []
notifications = false
ntfy_url = "https://ntfy.sh"
ntfy_topic = "homepulse-{secrets.token_urlsafe(18)}"
''')
    temp.replace(CONFIG)


def load():
    import tomllib
    return tomllib.loads(CONFIG.read_text()) if CONFIG.exists() else {}


def tailnet():
    try:
        status = json.loads(probe('tailscale','status','--json') or '{}')
        if status.get('BackendState')=='Running':
            return status['Self']['DNSName'].rstrip('.')
    except (KeyError,ValueError):
        pass
    return None


def address(config):
    return config.get('bind','127.0.0.1'),config.get('port',8787)


def url(config):
    host,port = address(config)
    if host=='0.0.0.0':
        host = '127.0.0.1'
    return f'http://{host}:{port}'


def serve(action,config):
    dns = tailnet() if config.get('tailscale',True) else None
    if not dns:
        if action=='on':
            print('Serve unavailable or disabled. See README.md#remote-access.')
        return
    try:
        routes = json.loads(probe('tailscale','serve','status','--json') or 'null')
        if routes is None:
            raise ValueError
        web = (routes.get('Web') or {}).get(dns+':443',{})
        handler = web.get('Handlers',{}).get('/')
        if handler and handler.get('Proxy')!=url(config):
            print('Leaving the existing HTTPS route in place. See README.md#remote-access.')
            return
        if action=='off':
            if handler:
                subprocess.run(['tailscale','serve','--https=443','--set-path=/','off'],timeout=20,check=True)
        elif action=='on' or handler:
            if not handler:
                subprocess.run(['tailscale','serve','--bg','--https=443',url(config)],timeout=20,check=True)
            print(f'https://{dns}/')
    except (OSError,ValueError,subprocess.SubprocessError):
        print('Check tailscale serve status. See README.md#remote-access.',file=sys.stderr)


def port_free(config):
    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
        try:
            sock.bind(address(config))
            return True
        except OSError:
            return False


def doctor():
    failed = False

    def check(ok,name,fix,level='WARN'):
        nonlocal failed
        if not ok and level=='FAIL':
            failed = True
        print('PASS' if ok else level,name,'' if ok else '→ '+fix)

    check(sys.platform=='linux','Linux','run on Linux with systemd','FAIL')
    python_ok = sys.version_info >= (3,11)
    check(python_ok,'Python >= 3.11','install Python 3.11+ and check python3 --version','FAIL')
    config = load() if python_ok else {}
    check(probe('systemctl','--user','show','-p','Version') is not None,
          'systemd user session','log in as a regular user and run systemctl --user status','FAIL')
    uid = str(os.getuid())
    check(probe('loginctl','show-user',uid,'-p','Linger','--value')=='yes',
          'Linger','sudo loginctl enable-linger $USER')
    group = probe('systemctl','show',f'user@{uid}.service','-p','ControlGroup','--value')
    controllers = probe('cat',f'/sys/fs/cgroup{group}/cgroup.controllers') if group else None
    check({'cpu','memory'} <= set((controllers or '').split()),'cgroup CPU and memory delegation',
          'sudo systemctl edit user@.service (set Delegate=cpu memory pids under [Service], then reboot)')
    check({'adm','systemd-journal'} & set((probe('id','-Gn') or '').split()),'System journal access',
          'sudo usermod -aG systemd-journal $USER then log in again')
    check(shutil.which('tailscale'),'Tailscale installed','optional, see README.md#remote-access')
    check(tailnet(),'Tailscale logged in','optional, sudo tailscale up')
    state = probe('systemctl','--user','show','homepulse','-p','ActiveState','--value')
    active = state=='active'
    legacy = CONFIG.parent.with_name('sysmon').exists() and probe('systemctl','--user','is-active','sysmon')=='active'
    free = port_free(config)
    port = address(config)[1]
    owner = 'homepulse' if active else 'sysmon (will migrate)' if legacy else None
    check(free or owner,f'Port {port} '+('available' if free else 'used by '+(owner or 'another process')),
          'ss -lntp then change port in config.toml','FAIL')
    enabled = probe('systemctl','--user','is-enabled','homepulse')=='enabled'
    if state=='failed':
        check(False,'Service failed','bin/homepulse logs','FAIL')
    else:
        check(active and enabled,'Service active and enabled','bin/homepulse on')
    return int(failed)


def main():
    args = sys.argv[1:]
    action = args[0] if args else ''
    if action=='doctor':
        return doctor()
    if sys.version_info < (3,11):
        sys.exit('homepulse needs Python 3.11 or later.')
    if action=='init':
        init()
        print(CONFIG)
    elif action=='on':
        migrate()
        init()
        config = load()
        UNIT.parent.mkdir(parents=True,exist_ok=True)
        template = (ROOT/'systemd/homepulse.service').read_text()
        directory = str(ROOT).replace('%','%%')
        if ROOT.is_relative_to(Path.home()):
            directory = '%h/'+str(ROOT.relative_to(Path.home())).replace('%','%%')
        temp = UNIT.with_suffix('.new')
        temp.write_text(template.replace('@ROOT@',directory)
                        .replace('@PYTHON@',json.dumps(sys.executable.replace('%','%%'))))
        temp.replace(UNIT)
        systemctl('daemon-reload')
        systemctl('enable','--now','homepulse')
        print(url(config))
        serve(action,config)
    elif action in ('off','uninstall'):
        if UNIT.exists() or probe('systemctl','--user','is-active','homepulse')=='active':
            systemctl('disable','--now','homepulse')
        serve('off',load())
        if action=='uninstall':
            UNIT.unlink(missing_ok=True)
            systemctl('daemon-reload')
            if args==['uninstall','--purge']:
                for folder in (DATA,CONFIG.parent):
                    if folder.exists():
                        shutil.rmtree(folder)
    elif action=='status':
        if probe('systemctl','--user','is-active','homepulse')=='active':
            config = load()
            print('ON',url(config))
            serve(action,config)
        else:
            print('OFF')
        systemctl('show','homepulse','-p','MemoryCurrent','-p','CPUUsageNSec')
    elif action=='logs':
        os.execlp('journalctl','journalctl','--user','-u','homepulse','-n','100','-f')
    elif action=='test-alert':
        os.execl(sys.executable,sys.executable,'-m','homepulse','test-alert')
    else:
        sys.exit('Usage: homepulse doctor|init|on|off|status|logs|test-alert|uninstall [--purge]')


if __name__=='__main__':
    sys.exit(main())
