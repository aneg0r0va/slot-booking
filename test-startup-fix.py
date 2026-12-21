import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

BASE=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location("installer",BASE/"scripts/install-startup-fix.py")
installer=importlib.util.module_from_spec(spec);spec.loader.exec_module(installer)


class StartupTests(unittest.TestCase):
    def test_installer_preserves_wrapped_and_frontend_start(self):
        for wrapped in (False,True):
            with self.subTest(wrapped=wrapped), tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp);(root/"scripts").mkdir()
                (root/"scripts/wait-booking-api.sh").write_text("# helper\n")
                path=root/"scripts/start.sh"
                original_wrapper=None
                if wrapped:
                    original_wrapper='# BVS_HOMEWORK_10_WRAPPER\nbash "$ROOT/scripts/start.before-hw10-abc123.sh"\npython3 "$ROOT/homework-10/hw10.py" start\n'
                    path.write_text(original_wrapper)
                    path=root/"scripts/start.before-hw10-abc123.sh"
                original="#!/bin/bash\n# *Path('frontend').glob('*')\n"+installer.ANCHOR+"\nforward() { true; }\n"
                path.write_text(original)
                with mock.patch.object(installer,"ROOT",root):
                    installer.install();after=path.read_text();installer.install()
                self.assertEqual(after,path.read_text())
                self.assertEqual(after.count(installer.MARKER),1)
                self.assertIn("*Path('frontend').glob('*')",after)
                self.assertLess(after.index(installer.MARKER),after.index("forward()"))
                backup=list((root/".startup-backups").rglob(path.name))
                self.assertEqual(len(backup),1);self.assertEqual(backup[0].read_text(),original)
                subprocess.run(["bash","-n",str(path)],check=True)
                if wrapped:self.assertEqual((root/"scripts/start.sh").read_text(),original_wrapper)

    def test_installer_conflict_has_no_mutation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/"scripts").mkdir()
            path=root/"scripts/start.sh";path.write_text("custom script\n")
            (root/"scripts/wait-booking-api.sh").write_text("helper\n")
            with mock.patch.object(installer,"ROOT",root),self.assertRaises(RuntimeError):installer.install()
            self.assertEqual(path.read_text(),"custom script\n");self.assertFalse((root/".startup-backups").exists())

    def helper(self,fail="",up_after=2):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);binary=root/"kubectl"
            binary.write_text('''#!/usr/bin/env python3
import json,os,sys
from pathlib import Path
p=Path(os.environ['FAKE_CALLS'])
with p.open('a') as f:f.write(json.dumps(sys.argv[1:])+'\\n')
a=' '.join(sys.argv[1:]);fail=os.environ['FAKE_FAIL']
if 'deployment/coredns' in a:sys.exit(1 if fail=='dns-rollout' else 0)
if 'nslookup' in a:sys.exit(1 if fail=='nslookup' else 0)
if 'kill -USR2 1' in a:sys.exit(1 if fail=='reload' else 0)
if '/metrics' in a:
 q=Path(os.environ['FAKE_COUNT']);n=int(q.read_text())+1 if q.exists() else 1;q.write_text(str(n))
 sys.exit(0 if n>=int(os.environ['FAKE_UP_AFTER']) else 1)
sys.exit(2)
''')
            binary.chmod(0o755)
            env=os.environ.copy();env.update(PATH=str(root)+os.pathsep+env['PATH'],FAKE_CALLS=str(root/'calls'),
                FAKE_COUNT=str(root/'count'),FAKE_FAIL=fail,FAKE_UP_AFTER=str(up_after),BOOKING_UPSTREAM_TIMEOUT="1" if fail=="timeout" else "12")
            result=subprocess.run(["bash",str(BASE/"scripts/wait-booking-api.sh"),"booking-hw6"],env=env,capture_output=True,text=True,timeout=20)
            calls=[json.loads(line) for line in (root/'calls').read_text().splitlines()]
            return result,calls

    def test_helper_orders_dns_reload_and_waits_for_up(self):
        result,calls=self.helper(up_after=2)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn("обе реплики",result.stdout)
        joined=[' '.join(call) for call in calls]
        self.assertIn("deployment/coredns",joined[0]);self.assertIn("nslookup",joined[1]);self.assertIn("kill -USR2 1",joined[2])
        self.assertEqual(sum('/metrics' in s for s in joined),2)
        self.assertTrue(all("https://localhost:8080" not in s for s in joined))
        # Execute the exact AWK expression sent to the Pod, using its actual shell quoting.
        remote=next(call[-1] for call in calls if '/metrics' in ' '.join(call))
        awk_command=remote.split('|',1)[1]
        for count in (0,1,2):
            lines='\n'.join(f'haproxy_server_status{{proxy="booking_api",server="app{i}",state="UP"}} 1' for i in range(count))
            lines+='\nhaproxy_server_status{proxy="booking_api",server="app8",state="MAINT"} 1\n'
            p=subprocess.run(['sh','-c',awk_command],input=lines,text=True,capture_output=True)
            self.assertEqual(p.returncode,0 if count==2 else 1,p.stderr)

    def test_helper_stops_on_dns_or_reload_failure(self):
        for failure in ('dns-rollout','nslookup','reload'):
            with self.subTest(failure=failure):
                result,calls=self.helper(fail=failure)
                self.assertNotEqual(result.returncode,0)
                self.assertFalse(any('/metrics' in ' '.join(c) for c in calls))
                self.assertNotIn("обе реплики",result.stdout)

    def test_helper_timeout_does_not_report_success(self):
        result,_=self.helper(fail='timeout',up_after=100000)
        self.assertEqual(result.returncode,1);self.assertIn("не подтвердил",result.stderr)
        self.assertNotIn("обе реплики API.",result.stdout)


if __name__=="__main__":unittest.main(verbosity=2)
