"""Offline behavior tests; these do NOT replace a live Graylog/minikube test."""
import contextlib
import http.server
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

from graylog_api import API, definition, provision
from logs import Outbox, component_states, discover, epoch, message, read_source, redactor

STAMP = "2026-12-21T12:34:56.123456789Z"


@contextlib.contextmanager
def server(handler):
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        yield "http://127.0.0.1:"+str(srv.server_address[1])
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join()


class LogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.box = Outbox(self.root/"outbox.sqlite3")
        self.addCleanup(self.box.db.close)

    def test_overlap_restart_and_identical_occurrences(self):
        line = STAMP+" identical message\n"
        self.assertIsNone(self.box.since("docker:abc"))
        self.box.ingest("docker:abc", "postgres", line*2, lambda x: x)
        self.box.ingest("docker:abc", "postgres", line*2, lambda x: x)
        self.assertEqual(self.box.db.execute("SELECT COUNT(*) FROM queue").fetchone()[0], 2)
        # A distinct container instance with identical content remains a distinct source.
        self.box.ingest("docker:new", "postgres", line, lambda x: x)
        self.assertEqual(self.box.db.execute("SELECT COUNT(*) FROM queue").fetchone()[0], 3)
        persisted = Outbox(self.root/"outbox.sqlite3")
        self.addCleanup(persisted.db.close)
        self.assertIsNotNone(persisted.since("docker:abc"))
        self.assertEqual(persisted.db.execute("SELECT COUNT(*) FROM queue WHERE sent=0").fetchone()[0], 3)

    def test_fractional_seconds_with_python_310_restrictions(self):
        import datetime
        import re
        original = datetime.datetime
        class StrictDatetime:
            @staticmethod
            def fromisoformat(value):
                match = re.search(r"\d\d:\d\d:\d\d\.(\d+)", value)
                if match and len(match[1]) not in (3, 6):
                    raise ValueError("Invalid microsecond component")
                return original.fromisoformat(value)
        with mock.patch("logs.dt.datetime", StrictDatetime):
            for digits in range(1, 10):
                with self.subTest(digits=digits):
                    stamp = "2026-12-21T14:53:54."+"123456789"[:digits]+"Z"
                    self.assertIsInstance(epoch(stamp), float)
            stamp = "2026-12-21T17:53:54.123456789+03:00"
            self.assertEqual(epoch(stamp), epoch("2026-12-21T14:53:54.123456Z"))
            self.assertIsInstance(epoch("2026-12-21T14:53:54Z"), float)

    def test_real_haproxy_rejection_enters_outbox_on_python_310(self):
        import datetime
        import re
        original = datetime.datetime
        class StrictDatetime:
            @staticmethod
            def fromisoformat(value):
                match = re.search(r"\d\d:\d\d:\d\d\.(\d+)", value)
                if match and len(match[1]) not in (3, 6):
                    raise ValueError("Invalid microsecond component")
                return original.fromisoformat(value)
        text = '127.0.0.1:33924 [21/Dec/2026:14:53:54.426] booking~ booking_api/app1 0/0/20/2/22 401 200 - - ---- 1/1/0/0/0 0/0 "GET /bookings/1 HTTP/1.1"'
        with mock.patch("logs.dt.datetime", StrictDatetime):
            invalid = self.box.ingest("k8s:uid/haproxy/0", "haproxy", STAMP+" "+text, lambda s: s)
        self.assertEqual(invalid, 0)
        row = self.box.db.execute("SELECT payload,sent FROM queue").fetchone()
        payload = json.loads(row[0])
        self.assertEqual(payload["_event_type"], "security_rejection")
        self.assertEqual(payload["_http_status"], 401)
        self.assertEqual(payload["_log_timestamp"], STAMP)
        self.assertEqual(row[1], 0)

    def test_http_failure_keeps_queue_then_success_marks_sent(self):
        self.box.ingest("source", "redis", STAMP+" start", lambda x: x)
        received = []

        class Handler(http.server.BaseHTTPRequestHandler):
            code = 503
            def do_POST(self):
                received.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                self.send_response(self.code)
                self.end_headers()
            def log_message(self, *_):
                pass

        with server(Handler) as url:
            self.box.flush(url+"/gelf")
            self.assertEqual(self.box.db.execute("SELECT sent FROM queue").fetchone()[0], 0)
            Handler.code = 202
            self.box.flush(url+"/gelf")
            self.assertEqual(self.box.db.execute("SELECT sent FROM queue").fetchone()[0], 1)
            self.box.flush(url+"/gelf")
            self.assertEqual(len(received), 2)
            self.assertEqual(received[0]["_event_id"], received[1]["_event_id"])

    def test_pending_records_survive_retention(self):
        self.box.event("postgres", "check", "component_down", "unavailable")
        with self.box.db:
            self.box.db.execute("UPDATE queue SET created=0")
        self.box.prune()
        self.assertEqual(self.box.db.execute("SELECT COUNT(*) FROM queue").fetchone()[0], 1)
        with self.box.db:
            self.box.db.execute("UPDATE queue SET sent=1")
        self.box.prune()
        self.assertEqual(self.box.db.execute("SELECT COUNT(*) FROM queue").fetchone()[0], 0)

    def test_haproxy_status_classification(self):
        for status in (200, 401, 403, 404, 405, 415, 429, 500, 503):
            log = f'10.244.0.1:2345 [21/Dec/2026:12:34:56.000] booking~ booking_api/app1 0/0/1/1/2 {status} 200 - - ---- 1/1/1/0/0 0/0 "GET /bookings/1 HTTP/1.1"'
            result = message("haproxy", "pod", STAMP, log)
            self.assertEqual(result["_http_status"], status)
            expected = "security_rejection" if status in (401, 403, 405, 415, 429) else "service_error" if status >= 500 else "http_access"
            self.assertEqual(result["_event_type"], expected)
            self.assertEqual(result["_client_ip"], "10.244.0.1")

    def test_deny_without_backend_and_nanosecond_timestamp(self):
        log = '10.244.0.1:2345 [21/Dec/2026:12:34:56.000] booking~ booking/<NOSRV> 0/-1/-1/-1/0 429 212 - - LR-- 1/1/0/0/0 0/0 "GET / HTTP/1.1"'
        result = message("haproxy", "pod", STAMP, log)
        self.assertEqual(result["_event_type"], "security_rejection")
        self.assertIsInstance(result["timestamp"], float)

    def test_redact_configured_secrets_and_urls(self):
        state = self.root/"state"
        (state/"security").mkdir(parents=True)
        (self.root/".env").write_text("POSTGRES_PASSWORD='secret_pg_123'\n")
        (state/"admin.token").write_text("admin_987654321")
        (state/"security"/"graylog.password").write_text("graylog_987654321")
        hide = redactor(self.root, state)
        text = hide('secret_pg_123 admin_987654321 graylog_987654321 postgres://user:otherpass@db token=unknown Bearer unknown2')
        for secret in ("secret_pg_123", "admin_987654321", "graylog_987654321", "otherpass", "unknown"):
            self.assertNotIn(secret, text)

    def test_bad_timestamp_is_ignored_without_losing_valid_message(self):
        invalid = self.box.ingest("x", "x", "warning: cli output\n2026-99-99T12:00Z invalid\n"+STAMP+" valid", lambda x: x)
        self.assertEqual(invalid, 1)
        self.assertEqual(self.box.db.execute("SELECT COUNT(*) FROM queue").fetchone()[0], 1)

    def test_read_source_keeps_stderr_and_initial_history(self):
        with mock.patch("logs.run", return_value=(STAMP+" stdout", STAMP+" stderr")) as call:
            _, _, text, error = read_source(("docker:id", "postgres", ["docker", "logs", "id"], None))
            self.assertIsNone(error)
            self.assertIn("stdout", text)
            self.assertIn("stderr", text)
            self.assertNotIn("--since", call.call_args.args[0])
        with mock.patch("logs.run", return_value=("", "")) as call:
            read_source(("k8s:uid", "api", ["kubectl", "logs", "pod"], STAMP))
            self.assertIn("--since-time", call.call_args.args[0])

    def test_discovery_covers_docker_k8s_replicas_and_previous(self):
        containers = [
            {"ID": "a", "Names": "booking-postgres"},
            {"ID": "legacy", "Names": "booking-app-1"},
            {"ID": "b", "Names": "booking-security-graylog-1", "Labels": "com.docker.compose.project=booking-security,com.docker.compose.service=graylog"}]
        pods = [{"metadata": {"name": f"api-{i}", "uid": str(i), "labels": {"app": "booking-api"}},
                 "spec": {"containers": [{"name": "api"}]},
                 "status": {"containerStatuses": [{"name": "api", "restartCount": i}]}} for i in (0, 1)]
        with mock.patch("logs.run", side_effect=[("\n".join(json.dumps(c) for c in containers), ""),
                                                 (json.dumps({"items": pods}), "")]):
            sources = discover("booking-hw6", "booking")
        self.assertEqual(len(sources), 5)
        self.assertEqual(sum(s[1] == "booking-api" for s in sources), 3)
        self.assertTrue(any("--previous=true" in s[2] for s in sources))
        self.assertFalse(any(s[0] == "docker:legacy" for s in sources))

    def test_component_zero_available_is_down_even_if_scaled_to_zero(self):
        deps = [{"metadata": {"name": n}, "status": {"availableReplicas": 0 if n == "notifier" else 2}}
                for n in ("notifier", "booking-api", "haproxy", "prometheus", "grafana")]
        healthy = (json.dumps([{"State": {"Running": True, "Health": {"Status": "healthy"}}}]), "")
        with mock.patch("logs.run", side_effect=[healthy]*4+[(json.dumps({"items": deps}), "")]):
            states = component_states("booking-hw6", "booking")
        self.assertFalse(states["notifier"])
        self.assertTrue(states["booking-api"])


class ProvisionTests(unittest.TestCase):
    def test_rest_create_wrapper_matches_graylog_71(self):
        seen = []
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                seen.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"]))),
                             self.headers.get("X-Requested-By")))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"id":"test"}')
            def log_message(self, *_):
                pass
        with server(Handler) as url:
            client = API("private-password", url)
            client.call("POST", "/events/definitions", {"title": "x"})
            client.call("POST", "/system/inputs", {"title": "y"})
        self.assertEqual(seen[0][1], {"entity": {"title": "x"}})
        self.assertEqual(seen[1][1], {"title": "y"})
        self.assertEqual(seen[0][2], "bvs-homework-10")

    def test_rules_have_distinct_thresholds_priority_and_notifications(self):
        alert = definition("alert", "event_type:component_down", 1, 3, "stream", "mail")
        warn = definition("warning", "event_type:security_rejection", 3, 2, "stream", "mail")
        self.assertEqual(alert["priority"], 3)
        self.assertEqual(warn["priority"], 2)
        self.assertEqual(warn["config"]["conditions"]["expression"]["right"]["value"], 3)
        self.assertEqual(warn["config"]["search_within_ms"], 60000)
        self.assertTrue(alert["notifications"])
        self.assertEqual(alert["state"], "ENABLED")

    def test_provision_is_idempotent_for_owned_entities(self):
        class Fake:
            def __init__(self):
                self.entities = {"inputs": [], "index_sets": [{"id": "default", "title": "Default",
                                "default": True, "index_analyzer": "standard", "field_type_refresh_interval": 5000,
                                "index_optimization_max_num_segments": 1, "index_optimization_disabled": False}],
                                 "streams": [], "notifications": [], "event_definitions": []}
                self.counter = 0
            def call(self, method, path, body=None):
                if method == "POST" and path.endswith("/resume"):
                    return {}
                key = "inputs" if "inputs" in path else "index_sets" if "index_sets" in path else "streams" if "streams" in path else "notifications" if "notifications" in path else "event_definitions"
                if method == "GET":
                    return {key: self.entities[key]}
                if method == "PUT":
                    return body
                self.counter += 1
                entity = dict(body, id=str(self.counter))
                self.entities[key].append(entity)
                return {"stream_id": entity["id"]} if key == "streams" else entity
        fake = Fake()
        first = provision(fake)
        second = provision(fake)
        self.assertEqual(first, second)
        self.assertEqual(len(fake.entities["event_definitions"]), 2)
        self.assertEqual(len(fake.entities["notifications"]), 1)
        self.assertEqual(len(fake.entities["index_sets"]), 2)


class InstallerTests(unittest.TestCase):
    def test_initial_credentials_are_private_and_reused(self):
        import hw10
        import hashlib
        import stat
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            state = base/"state"
            sec = state/"security"
            with mock.patch.object(hw10, "ROOT", base/"repo"), mock.patch.object(hw10, "STATE", state), mock.patch.object(hw10, "SEC", sec):
                first = hw10.credentials()
                before = (sec/"compose.env").read_bytes()
                self.assertEqual(hw10.credentials(), first)
                self.assertEqual((sec/"compose.env").read_bytes(), before)
                self.assertIn(hashlib.sha256(first.encode()).hexdigest().encode(), before)
                for name in ("graylog.password", "compose.env"):
                    self.assertEqual(stat.S_IMODE((sec/name).stat().st_mode), 0o600)
                with self.assertRaises(FileExistsError):
                    hw10.private_file(sec/"graylog.password", "replacement")
                self.assertEqual((sec/"graylog.password").read_text().strip(), first)

    def test_incomplete_credentials_are_preserved(self):
        import hw10
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            sec = base/"state"/"security"
            sec.mkdir(parents=True)
            (sec/"graylog.password").write_text("existing-password")
            with mock.patch.object(hw10, "ROOT", base/"repo"), mock.patch.object(hw10, "STATE", base/"state"), mock.patch.object(hw10, "SEC", sec):
                with self.assertRaises(RuntimeError):
                    hw10.credentials()
            self.assertEqual((sec/"graylog.password").read_text(), "existing-password")
            self.assertFalse((sec/"compose.env").exists())

    def test_preserves_current_scripts_and_idempotent_reinstall(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("docker-compose.yml", "compose.integrated.yml", "deploy/integrated/kustomization.yaml",
                         "homework-8/haproxy.cfg", "scripts/start.sh", "scripts/stop.sh"):
                path = root/name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("#!/usr/bin/env bash\necho original\n")
            spec = importlib.util.spec_from_file_location("installer", Path(__file__).with_name("install.py"))
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            with mock.patch.object(mod, "ROOT", root):
                mod.install()
                start = (root/"scripts/start.sh").read_text()
                mod.install()
                self.assertEqual(start, (root/"scripts/start.sh").read_text())
            self.assertEqual(len(list((root/"scripts").glob("start.before-hw10-*"))), 1)
            for p in (root/"scripts").glob("*.sh"):
                subprocess.run(["bash", "-n", str(p)], check=True)
            self.assertLess(start.index('bash "$ROOT/scripts/'), start.index('python3 "$ROOT/'))
            stop = (root/"scripts/stop.sh").read_text()
            self.assertLess(stop.index('python3 "$ROOT/'), stop.index('bash "$ROOT/scripts/'))


if __name__ == "__main__":
    unittest.main(verbosity=2)
