import os
import subprocess
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from homepulse import cli


class Install(unittest.TestCase):
    def setUp(self):
        home = TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.home = Path(home.name)
        self.config = self.home/'.config/homepulse/config.toml'
        self.data = self.home/'.local/share/homepulse'
        self.unit = self.home/'.config/systemd/user/homepulse.service'
        paths = patch.multiple(cli,CONFIG=self.config,DATA=self.data,UNIT=self.unit)
        paths.start()
        self.addCleanup(paths.stop)

    def test_init_in_empty_home(self):
        env = dict(os.environ,HOME=str(self.home))
        for _ in range(2):
            subprocess.check_output([cli.ROOT/'bin/homepulse','init'],env=env)
            self.assertEqual(cli.load()['watched'],[])
            self.assertFalse(cli.load()['notifications'])
            self.assertFalse(self.unit.exists())
            self.assertEqual(self.config.stat().st_mode & 0o077,0)

    @patch('homepulse.cli.probe',return_value=None)
    @patch('homepulse.cli.systemctl')
    def test_on_moves_config_and_database_once(self,ctl,probe):
        old_config = self.home/'.config/sysmon/config.toml'
        old_config.parent.mkdir(parents=True)
        content = b'watched = ["sshd"]\n'
        old_config.write_bytes(content)
        old_data = self.home/'.local/share/sysmon'
        old_data.mkdir(parents=True)
        old_unit = self.unit.with_name('sysmon.service')
        old_unit.parent.mkdir(parents=True)
        old_unit.touch()
        for suffix in ('','-wal','-shm'):
            (old_data/('sysmon.db'+suffix)).write_text('db'+suffix)
        with patch('sys.argv',['homepulse','on']), redirect_stdout(StringIO()):
            cli.main()
            cli.main()
        self.assertEqual(self.config.read_bytes(),content)
        self.assertFalse(any(p.exists() for p in (old_config.parent,old_data,old_unit)))
        for suffix in ('','-wal','-shm'):
            self.assertEqual((self.data/('homepulse.db'+suffix)).read_text(),'db'+suffix)
        self.assertEqual([c.args for c in ctl.call_args_list],
                         [('disable','--now','sysmon')]+[('daemon-reload',),('enable','--now','homepulse')]*2)

    @patch('homepulse.cli.port_free',return_value=True)
    @patch('homepulse.cli.shutil.which',return_value=None)
    @patch('homepulse.cli.probe',return_value=None)
    def test_doctor(self,probe,which,free):
        def run():
            output = StringIO()
            with redirect_stdout(output):
                status = cli.doctor()
            self.assertEqual(len(output.getvalue().splitlines()),10)
            return status,output.getvalue()
        status,report = run()
        self.assertEqual(status,1)
        self.assertIn('FAIL systemd',report)
        self.assertIn('sudo loginctl enable-linger $USER',report)
        self.assertIn('WARN Tailscale',report)
        probe.side_effect = lambda *args: {'systemctl':'ok','loginctl':'yes','id':'adm',
                                           'cat':'cpu memory'}.get(args[0])
        self.assertEqual(run()[0],0)
        free.return_value = False
        self.assertIn('FAIL Port',run()[1])
        with patch('sys.version_info',(3,10)),patch('sys.platform','darwin'):
            self.assertIn('FAIL Python',run()[1])
            self.assertIn('FAIL Linux',run()[1])

    @patch('homepulse.cli.probe',return_value=None)
    @patch('homepulse.cli.subprocess.run')
    def test_no_serve_when_logged_out(self,run,probe):
        with redirect_stdout(StringIO()):
            cli.serve('on',{})
        run.assert_not_called()

    @patch('homepulse.cli.systemctl')
    def test_migration_refuses_conflicting_history(self,ctl):
        self.data.mkdir(parents=True)
        (self.data/'homepulse.db').write_bytes(b'current')
        old = self.data.with_name('sysmon')
        old.mkdir()
        (old/'sysmon.db').write_bytes(b'original')
        with self.assertRaises(SystemExit):
            cli.migrate()
        ctl.assert_not_called()
        self.assertEqual((self.data/'homepulse.db').read_bytes(),b'current')
        self.assertEqual((old/'sysmon.db').read_bytes(),b'original')

    @patch('homepulse.cli.probe')
    @patch('homepulse.cli.subprocess.run')
    def test_serve_uses_only_the_monitor_route(self,run,probe):
        import json
        status = json.dumps(dict(BackendState='Running',Self=dict(DNSName='node.test.')))
        def route(port):
            proxy = {'Proxy':f'http://127.0.0.1:{port}'}
            return json.dumps({'Web':{'node.test:443':{'Handlers':{'/':proxy}}}})
        probe.side_effect = [status,'{}',status,route(8787),status,route(9000),status,route(8787)]
        with redirect_stdout(StringIO()):
            cli.serve('on',{})
            cli.serve('on',{})
            cli.serve('off',{})
            cli.serve('off',{})
            cli.serve('on',{'tailscale':False})
        self.assertEqual([call.args[0] for call in run.call_args_list],[
            ['tailscale','serve','--bg','--https=443','http://127.0.0.1:8787'],
            ['tailscale','serve','--https=443','--set-path=/','off']])
