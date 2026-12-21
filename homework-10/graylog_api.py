"""Provision Graylog Open through its REST API. No external Python dependencies."""
import base64
import json
import urllib.error
import urllib.parse
import urllib.request

PREFIX = "BVS10 / "


class API:
    def __init__(self, password, url="http://127.0.0.1:19000/api"):
        self.url = url
        self.auth = "Basic " + base64.b64encode(("admin:"+password).encode()).decode()

    def call(self, method, path, body=None):
        # Graylog 7.1 create endpoints use CreateEntityRequest; updates take the DTO directly.
        if method == "POST" and path in ("/streams", "/events/notifications", "/events/definitions"):
            body = {"entity": body}
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.url+path, data=data, method=method, headers={
            "Authorization": self.auth, "X-Requested-By": "bvs-homework-10",
            "Content-Type": "application/json", "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=15) as response:
                raw = response.read()
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            # Validation errors help diagnose incompatible server versions. Do not echo request secrets.
            detail = e.read().decode(errors="replace")[:1500]
            raise RuntimeError(f"Graylog {method} {path}: HTTP {e.code}: {detail}") from None


def index_set(api):
    sets = api.call("GET", "/system/indices/index_sets?skip=0&limit=100")["index_sets"]
    existing = [x for x in sets if x["title"] == PREFIX+"logs"]
    if existing:
        return existing[0]["id"]
    # Copy configurable fields from the server's own defaults, not response-only metadata.
    base = next((x for x in sets if x.get("default")), sets[0])
    allowed = {"title", "description", "index_prefix", "shards", "replicas", "rotation_strategy_class",
               "rotation_strategy", "retention_strategy_class", "retention_strategy", "index_analyzer",
               "index_optimization_max_num_segments", "index_optimization_disabled", "writable",
               "field_type_refresh_interval", "field_type_profile", "field_restrictions"}
    body = {k: v for k, v in base.items() if k in allowed}
    rotation = "org.graylog2.indexer.rotation.strategies.SizeBasedRotationStrategy"
    retention = "org.graylog2.indexer.retention.strategies.DeletionRetentionStrategy"
    body.update(title=PREFIX+"logs", description="Учебные журналы slot-booking: 3 индекса по 100 MiB",
                index_prefix="bvs10", shards=1, replicas=0, writable=True, use_legacy_rotation=True,
                rotation_strategy_class=rotation,
                rotation_strategy={"type": rotation+"Config", "max_size": 100*1024*1024},
                retention_strategy_class=retention,
                retention_strategy={"type": retention+"Config", "max_number_of_indices": 3})
    return api.call("POST", "/system/indices/index_sets", body)["id"]


def stream(api, index_id):
    matches = [s for s in api.call("GET", "/streams")["streams"] if s["title"] == PREFIX+"slot-booking"]
    if matches:
        api.call("POST", f"/streams/{matches[0]['id']}/resume")
        return matches[0]["id"]
    result = api.call("POST", "/streams", {
        "title": PREFIX+"slot-booking", "description": "Все компоненты основного стенда",
        "index_set_id": index_id, "matching_type": "AND", "remove_matches_from_default_stream": True,
        "rules": [{"field": "bvs_project", "value": "slot-booking", "type": 1,
                   "inverted": False, "description": "Project marker"}]})
    ident = result["stream_id"]
    api.call("POST", f"/streams/{ident}/resume")
    return ident


def definition(title, query, threshold, priority, stream_id, notification_id):
    return {
        "title": PREFIX+title,
        "description": ("Проверка каждые 15 с, окно 60 с. "
                        + ("Недоступен обязательный компонент или есть HTTP 5xx." if priority == 3
                           else "Не менее 3 отказов доступа/блокировок WAF за минуту.")),
        "priority": priority, "alert": True,
        "config": {
            "type": "aggregation-v1", "query": query, "query_parameters": [], "filters": [],
            "streams": [stream_id], "stream_categories": [], "group_by": [],
            "series": [{"id": "count", "type": "count", "field": None}],
            "conditions": {"expression": {"expr": ">=", "left": {"expr": "number-ref", "ref": "count"},
                                           "right": {"expr": "number", "value": threshold}}},
            "search_within_ms": 60000, "execute_every_ms": 15000,
            "use_cron_scheduling": False, "event_limit": 100,
        },
        "field_spec": {}, "key_spec": [],
        "notification_settings": {"grace_period_ms": 120000, "backlog_size": 5},
        "notifications": [{"notification_id": notification_id, "notification_parameters": None}],
        "storage": [{"type": "persist-to-streams-v1", "streams": ["000000000000000000000002"]}],
        "state": "ENABLED",
    }


def provision(api):
    inputs = api.call("GET", "/system/inputs")["inputs"]
    title = PREFIX+"GELF HTTP"
    if not any(i["title"] == title for i in inputs):
        api.call("POST", "/system/inputs", {
            "title": title, "type": "org.graylog2.inputs.gelf.http.GELFHttpInput", "global": True,
            "configuration": {"bind_address": "0.0.0.0", "port": 12202,
                              "recv_buffer_size": 1048576, "number_worker_threads": 2,
                              "enable_cors": False, "tls_enable": False,
                              "decompress_size_limit": 8388608}})
    sid = stream(api, index_set(api))
    title = PREFIX+"local email"
    notifications = api.call("GET", "/events/notifications?page=1&per_page=100")["notifications"]
    current = next((n for n in notifications if n["title"] == title), None)
    if current:
        nid = current["id"]
    else:
        nid = api.call("POST", "/events/notifications", {
            "title": title, "description": "Локальная доставка в Mailpit; внешняя почта не используется",
            "config": {
                "type": "email-notification-v1", "sender": "graylog@booking.test",
                "subject": "${event_definition_title}",
                "body_template": "${event_definition_title}\n${event_definition_description}\n"
                                 "Time: ${event.timestamp}\nPriority: ${event.priority}\n${event.message}\n"
                                 "${foreach backlog message}${message}\n${end}",
                "email_recipients": ["operator@booking.test"], "user_recipients": [],
                "time_zone": "Europe/Moscow", "html_body_template": "",
            }})["id"]
    old = api.call("GET", "/events/definitions?page=1&per_page=100")["event_definitions"]
    ids = {}
    for name, query, count, priority in [
        ("ALERT - component failure", "event_type:(component_down OR service_error)", 1, 3),
        ("WARNING - repeated access rejection", "event_type:security_rejection", 3, 2),
    ]:
        body = definition(name, query, count, priority, sid, nid)
        current = next((d for d in old if d["title"] == body["title"]), None)
        if current:
            ident = current["id"]
            api.call("PUT", "/events/definitions/"+ident, body | {"id": ident})
        else:
            ident = api.call("POST", "/events/definitions", body)["id"]
        ids[name] = ident
    return {"stream_id": sid, "notification_id": nid, "definitions": ids}


def search(api, query, seconds=300, limit=1):
    params = urllib.parse.urlencode({"query": query, "range": seconds, "limit": limit,
                                    "sort": "timestamp:desc"})
    return api.call("GET", "/search/universal/relative?"+params)
