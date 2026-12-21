import importlib.util
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

SOURCE=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location("frontend_installer",SOURCE/"install-frontend.py")
installer=importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)


class InstallationTests(unittest.TestCase):
    def tree(self,root,wrapped=False):
        names=["handlers.go","Dockerfile","homework-8/haproxy.cfg","scripts/start.sh","frontend.go",
               "frontend/index.html","frontend/app.js","frontend/style.css","deploy/integrated/kustomization.yaml"]
        for name in names:
            path=root/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_text("placeholder\n")
        (root/"handlers.go").write_text('''package main
func routes() {
	mux.HandleFunc("GET /{$}", func(w http.ResponseWriter, r *http.Request) {
		fmt.Fprint(w, "hello-world")
	})
	mux.HandleFunc("GET /health", h.health)
}
''')
        (root/"Dockerfile").write_text("COPY *.go schema.sql ./\nRUN CGO_ENABLED=0 go build -o /server .\n")
        (root/"homework-8/haproxy.cfg").write_text("    acl read_path path / /health\n    http-request lua.booking_waf_rate\n")
        start=root/"scripts/start.sh"
        if wrapped:
            start.write_text('#!/bin/bash\n# BVS_HOMEWORK_10_WRAPPER\nbash "$ROOT/scripts/start.before-hw10-abcdef123456.sh" "$@"\npython3 "$ROOT/homework-10/hw10.py" start\n')
            start=root/"scripts/start.before-hw10-abcdef123456.sh"
        start.write_text("#!/bin/bash\nTAG=$(python3 - <<'PY'\nfrom pathlib import Path\nfor p in sorted([*Path('.').glob('*.go'),Path('schema.sql')]):\n print(p)\nPY\n)\n")
        return start

    def test_wrapped_and_unwrapped_idempotent_install(self):
        for wrapped in (False,True):
            with self.subTest(wrapped=wrapped), tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp);start=self.tree(root,wrapped)
                original_wrapper=(root/"scripts/start.sh").read_bytes() if wrapped else None
                before_handlers=(root/"handlers.go").read_bytes()
                with mock.patch.object(installer,"ROOT",root):
                    installer.install()
                    after={p:p.read_bytes() for p in (root/"handlers.go",start,root/"Dockerfile",root/"homework-8/haproxy.cfg")}
                    installer.install()
                    self.assertTrue(all(p.read_bytes()==content for p,content in after.items()))
                backups=list((root/".frontend-backups").iterdir())
                self.assertEqual(len(backups),1)
                self.assertEqual((backups[0]/"handlers.go").read_bytes(),before_handlers)
                self.assertIn("*Path('frontend').glob('*')",start.read_text())
                self.assertIn("/session",(root/"homework-8/haproxy.cfg").read_text())
                self.assertIn("http-request lua.booking_waf_rate",(root/"homework-8/haproxy.cfg").read_text())
                subprocess.run(["bash","-n",str(start)],check=True)
                if wrapped:self.assertEqual((root/"scripts/start.sh").read_bytes(),original_wrapper)

    def test_conflict_leaves_all_existing_files_untouched(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);self.tree(root)
            (root/"Dockerfile").write_text("custom build unsupported\n")
            before={p:p.read_bytes() for p in root.rglob('*') if p.is_file()}
            with mock.patch.object(installer,"ROOT",root), self.assertRaises(RuntimeError):installer.install()
            self.assertTrue(all(p.read_bytes()==content for p,content in before.items()))
            self.assertFalse((root/".frontend-backups").exists())


if __name__=="__main__":unittest.main(verbosity=2)
