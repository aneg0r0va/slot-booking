"""Read-only CLI log collection with a durable local outbox. Python stdlib only."""
import collections
import concurrent.futures
import datetime as dt
import hashlib
import json
import re
import sqlite3
import subprocess
import time
import urllib.request

UTC = dt.timezone.utc
STAMP = re.compile(r"^(\d{4}-\d\d-\d\dT\S+) (.*)$")
HTTPLOG = re.compile(r"\s\S+\s+\S+/\S+\s+(?:-?\d+/){4}-?\d+\s+(\d{3})\s")


def now():
    return dt.datetime.now(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def epoch(stamp):
    # Python 3.10 accepts only 3 or 6 fractional digits. Container runtimes emit
    # RFC3339Nano (up to 9). Normalize for arithmetic, retain raw stamp for IDs.
    stamp = re.sub(r"(\d{2}:\d{2}:\d{2})\.(\d+)",
                   lambda m: m[1]+"."+m[2][:6].ljust(6, "0"), stamp, count=1)
    return dt.datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()


def run(args, timeout=25):
    p = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       timeout=timeout, encoding="utf-8", errors="replace")
    if p.returncode:
        # Do not echo stderr: it can contain credentials from a failed CLI call.
        raise RuntimeError(f"{args[0]}: command failed (exit {p.returncode})")
    return p.stdout, p.stderr


def redactor(root, state):
    values = []
    for env in (root / ".env", state / "security" / "compose.env"):
        if not env.exists():
            continue
        for line in env.read_text().splitlines():
            key, sep, value = line.partition("=")
            if sep and any(x in key.upper() for x in ("PASSWORD", "TOKEN", "SECRET")):
                value = value.strip().strip("\"'")
                if len(value) >= 6:
                    values.append(value)
    for path in state.rglob("*"):
        if path.suffix in (".token", ".password") and path.is_file():
            value = path.read_text().strip()
            if len(value) >= 6:
                values.append(value)

    def redact(message):
        for value in sorted(values, key=len, reverse=True):
            message = message.replace(value, "[REDACTED]")
        message = re.sub(r"(?i)Bearer\s+[^\s\"']+", "Bearer [REDACTED]", message)
        message = re.sub(r"(\w+://)[^\s/@:]+:[^\s/@]+@", r"\1[REDACTED]@", message)
        message = re.sub(r'(?i)((?:password|token|secret|authorization)[\"\s]*[=:][\"\s]*)[^\s&,\"}]+',
                         r"\1[REDACTED]", message)
        return message[:65536]
    return redact


def message(component, source, stamp, text, redact=lambda s: s, **extra):
    text = redact(text)
    out = {"version": "1.1", "host": source, "short_message": text[:2048],
           "full_message": text, "timestamp": epoch(stamp), "level": 6,
           "_bvs_project": "slot-booking", "_component": component,
           "_event_type": "component_log", **extra}
    # HAProxy's standard HTTP log contains all denied requests, including WAF
    # responses that never reach the API. Do not treat 404 as an access violation.
    match = HTTPLOG.search(text) if component == "haproxy" else None
    if match:
        status = int(match[1])
        out["_http_status"] = status
        out["_event_type"] = "http_access"
        if status in (401, 403, 405, 415, 429):
            out.update(_event_type="security_rejection", level=4)
        elif status >= 500:
            out.update(_event_type="service_error", level=3)
        ip = re.search(r"(\d{1,3}(?:\.\d{1,3}){3}):\d+\s+\[", text)
        if ip:
            out["_client_ip"] = ip[1]
    elif re.search(r"\b(ERROR|FATAL|PANIC)\b", text):
        out["level"] = 3
    elif re.search(r"\bWARN(?:ING)?\b", text):
        out["level"] = 4
    return out


class Outbox:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript('''
          CREATE TABLE IF NOT EXISTS queue(
            id TEXT PRIMARY KEY, payload TEXT NOT NULL, created REAL NOT NULL, sent INTEGER NOT NULL DEFAULT 0);
          CREATE TABLE IF NOT EXISTS cursors(source TEXT PRIMARY KEY, stamp TEXT NOT NULL);
        ''')

    def since(self, source):
        row = self.db.execute("SELECT stamp FROM cursors WHERE source=?", (source,)).fetchone()
        if not row:
            return None  # First read imports all retained logs, including silent services' startup.
        t = epoch(row[0]) - 2
        return dt.datetime.fromtimestamp(t, UTC).isoformat().replace("+00:00", "Z")

    def ingest(self, source, component, lines, redact):
        counts = collections.Counter()
        latest = None
        invalid_timestamps = 0
        with self.db:
            for line in lines.splitlines():
                m = STAMP.match(line)
                if not m:
                    continue
                stamp, text = m.groups()
                try:
                    when = epoch(stamp)
                except ValueError:
                    invalid_timestamps += 1
                    continue
                # Occurrence preserves two identical entries sharing one timestamp.
                counts[(stamp, text)] += 1
                ident = hashlib.sha256(json.dumps(
                    [source, stamp, text, counts[(stamp, text)]], ensure_ascii=False).encode()).hexdigest()
                self.put(ident, message(component, source, stamp, text, redact,
                                        _event_id=ident, _log_timestamp=stamp))
                if latest is None or when > epoch(latest):
                    latest = stamp
            previous = self.db.execute("SELECT stamp FROM cursors WHERE source=?", (source,)).fetchone()
            if latest and (not previous or epoch(latest) > epoch(previous[0])):
                self.db.execute("INSERT OR REPLACE INTO cursors VALUES (?,?)", (source, latest))
        return invalid_timestamps

    def put(self, ident, payload):
        self.db.execute("INSERT OR IGNORE INTO queue(id,payload,created) VALUES(?,?,?)",
                        (ident, json.dumps(payload, ensure_ascii=False), time.time()))

    def event(self, component, source, kind, text, level=6, **fields):
        stamp = now()
        ident = hashlib.sha256((source + stamp + kind + text).encode()).hexdigest()
        with self.db:
            self.put(ident, message(component, source, stamp, text,
                                   _event_type=kind, _event_id=ident, **fields) | {"level": level})

    def flush(self, url):
        for ident, payload in self.db.execute(
                "SELECT id,payload FROM queue WHERE sent=0 ORDER BY created LIMIT 2000").fetchall():
            req = urllib.request.Request(url, data=payload.encode(),
                                         headers={"Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=5) as response:
                    if response.status not in (200, 202, 204):
                        return
            except OSError:
                return  # Keep queued until Graylog accepts it.
            with self.db:
                self.db.execute("UPDATE queue SET sent=1 WHERE id=?", (ident,))

    def prune(self):
        # Keep IDs for seven days to deduplicate overlap and retries. Never prune pending logs.
        with self.db:
            self.db.execute("DELETE FROM queue WHERE sent=1 AND created<?", (time.time()-7*86400,))


def discover(profile, namespace):
    docker = []
    raw, _ = run(["docker", "container", "ls", "-a", "--format", "{{json .}}"])
    for line in raw.splitlines():
        c = json.loads(line)
        name, labels = c["Names"], c.get("Labels", "")
        if name.startswith("booking-") or "com.docker.compose.project=booking-security" in labels or name == profile:
            docker.append(c)
    pods = json.loads(run(["kubectl", "--context", profile, "-n", namespace,
                          "get", "pods", "-o", "json"])[0])["items"]
    sources = []
    for c in docker:
        name = c["Names"]
        # Deliberately exclude historical Compose API/gateway instances: main route is Kubernetes.
        if name in {"booking-app-1", "booking-app-2", "booking-apigw", "booking-haproxy", "booking-notifier"}:
            continue
        component = name.removeprefix("booking-")
        if "com.docker.compose.project=booking-security" in c.get("Labels", ""):
            match = re.search(r"(?:^|,)com.docker.compose.service=([^,]+)", c["Labels"])
            component = match[1] if match else component
        if name == profile:
            component = "minikube-node"
        sources.append(("docker:"+c["ID"], component, ["docker", "logs", "--timestamps", c["ID"]]))
    for pod in pods:
        name, uid = pod["metadata"]["name"], pod["metadata"]["uid"]
        app = pod["metadata"].get("labels", {}).get("app", name)
        statuses = {s["name"]: s for s in pod.get("status", {}).get("containerStatuses", [])}
        for c in pod["spec"].get("containers", []) + pod["spec"].get("initContainers", []):
            status = statuses.get(c["name"], {})
            restart = status.get("restartCount", 0)
            args = ["kubectl", "--context", profile, "-n", namespace,
                    "logs", name, "-c", c["name"], "--timestamps=true", "--tail=-1"]
            sources.append((f"k8s:{uid}/{c['name']}/{restart}", app, args))
            if restart:
                sources.append((f"k8s:{uid}/{c['name']}/{restart-1}", app, args + ["--previous=true"]))
    return sources


def read_source(item):
    source, component, args, since = item
    flag = "--since" if args[0] == "docker" else "--since-time"
    try:
        stdout, stderr = run(args+([flag, since] if since else []), timeout=30)
        # Docker logs sends container stderr to stderr; kubectl combines both.
        return source, component, stdout + "\n" + stderr, None
    except (RuntimeError, subprocess.TimeoutExpired) as e:
        return source, component, "", str(e)


def component_states(profile, namespace):
    states = {}
    for name in ("postgres", "redis", "rabbitmq", "pg-backup"):
        try:
            val = json.loads(run(["docker", "inspect", "booking-"+name])[0])[0]["State"]
            states[name] = bool(val.get("Running")) and val.get("Health", {}).get("Status", "healthy") == "healthy"
        except RuntimeError:
            states[name] = False
    deps = json.loads(run(["kubectl", "--context", profile, "-n", namespace,
                          "get", "deployments", "-o", "json"])[0])["items"]
    by_name = {d["metadata"]["name"]: d for d in deps}
    for name in ("booking-api", "notifier", "haproxy", "prometheus", "grafana"):
        states[name] = by_name.get(name, {}).get("status", {}).get("availableReplicas", 0) > 0
    return states


def collect(root, state, profile, namespace, stop):
    outbox = Outbox(state / "security" / "outbox.sqlite3")
    redact = redactor(root, state)
    last_heartbeat = 0
    while not stop.is_set():
        try:
            sources = discover(profile, namespace)
            jobs = [(*s, outbox.since(s[0])) for s in sources]
            with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
                results = list(pool.map(read_source, jobs))
            failures = []
            for source, component, lines, error in results:
                if error:
                    failures.append(source)
                else:
                    invalid = outbox.ingest(source, component, lines, redact)
                    if invalid:
                        failures.append(f"{source}: invalid timestamps={invalid}")
            if failures:
                print("Log read failed for " + ", ".join(failures), flush=True)
            states = component_states(profile, namespace)
            for component, up in states.items():
                if not up:
                    outbox.event(component, "component-check", "component_down",
                                 f"Required component unavailable: {component}", level=3)
            if time.time() - last_heartbeat >= 30:
                outbox.event("log-collector", "host-collector", "collector_heartbeat",
                             f"Collection active; sources={len(sources)}; read_errors={len(failures)}",
                             _source_count=len(sources), _read_errors=len(failures))
                last_heartbeat = time.time()
            outbox.flush("http://127.0.0.1:12202/gelf")
            outbox.prune()
            pending = outbox.db.execute("SELECT COUNT(*) FROM queue WHERE sent=0").fetchone()[0]
            (state / "security" / "collector-status.json").write_text(json.dumps({
                "timestamp": now(), "pending": pending, "sources": len(sources),
                "read_errors": failures, "components": states}, indent=2))
        except Exception as e:
            # Flush also during CLI outages so a queued failure remains deliverable.
            outbox.flush("http://127.0.0.1:12202/gelf")
            print(f"Collector cycle failed: {type(e).__name__}: {redact(str(e))}", flush=True)
        stop.wait(10)
