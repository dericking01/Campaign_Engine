"""Mock Kannel sendsms gateway for the isolated staging environment.

Speaks the same HTTP interface the engine uses (GET /cgi-bin/sendsms with
username/password/from/to/text) on several ports (mirroring the real
6016/6017/6018 split) and NEVER forwards anything anywhere: this file
contains no outbound network code at all, and in staging it runs on an
`internal: true` Docker network with no route out.

Failure injection (POST /admin/scenario, JSON):
    {"mode": "accept"}                    0: Accepted for delivery (HTTP 202)
    {"mode": "reject"}                    permanent reject (HTTP 400)
    {"mode": "auth_fail"}                 HTTP 403 Authorization failed
    {"mode": "http_503"}                  HTTP 503 (queue full / SMSC down)
    {"mode": "http_500"}                  HTTP 500 (internal error, nothing queued)
    {"mode": "queued"}                    "3: Queued for later delivery" (HTTP 202, accepted)
    {"mode": "reset_no_accept"}           close socket w/o response, NOT accepted (client
                                          cannot tell this apart from accept_then_drop)
    {"mode": "unexpected_body"}           HTTP 200 with a non-Kannel body
    {"mode": "delay", "delay_ms": 2000}   accept after a delay
    {"mode": "read_timeout"}              accept connection, never answer (holds 60 s)
    {"mode": "accept_then_drop"}          record as accepted, close socket w/o response
    {"mode": "connection_refused"}        sendsms listeners closed -> ECONNREFUSED
    {"mode": "connect_timeout"}           listeners replaced by a full, never-accepting
                                          backlog -> client connect timeout
    {"mode": "outage"}                    full gateway outage: listeners closed (new
                                          connections refused) AND every established
                                          keep-alive connection shut down; a request
                                          already in flight is reset without a response
Optional on any scenario: "match_to": "<msisdn or prefix>" (scope the rule to
some recipients), "count": N (apply N times, then fall back to accept).
Latency: POST /admin/latency {"base_ms": 30, "jitter_ms": 20} (default 30/20).

Scale (Phase 2): only a bounded ring of recent records is kept in memory;
duplicate detection is an O(1) (to, text) index; the full record stream
(with millisecond timestamps, used for TPS measurement) is the JSONL file.
Keep-alive is on unless MOCK_KEEPALIVE=0; idle connections close after
MOCK_IDLE_TIMEOUT_S (default 30 s).

Inspection (admin port, header X-Mock-Admin-Token required):
    GET  /admin/messages?to=&limit=   recorded submissions (newest first)
    GET  /admin/otp?to=<msisdn>       latest verification code sent to that recipient
    GET  /admin/stats                 totals per outcome + duplicate (to,text) pairs
    GET  /admin/otlp?limit=           alert log records received on POST /v1/logs
                                      (stand-in for the AfyaCall OTel collector)
    POST /admin/reset                 clear records + scenario back to accept
    GET  /healthz                     (no token) liveness
"""

from __future__ import annotations

import json
import os
import random
import re
import socket
import threading
import time
from collections import Counter, deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

SMS_PORTS = [int(p) for p in os.environ.get("MOCK_SMS_PORTS", "13013,13014,13015").split(",")]
ADMIN_PORT = int(os.environ.get("MOCK_ADMIN_PORT", "13080"))
USERNAME = os.environ.get("MOCK_KANNEL_USERNAME", "mock")
PASSWORD = os.environ.get("MOCK_KANNEL_PASSWORD", "mock")
ADMIN_TOKEN = os.environ.get("MOCK_ADMIN_TOKEN", "")
RECORD_PATH = os.environ.get("MOCK_RECORD_PATH", "/data/submissions.jsonl")

KEEPALIVE = os.environ.get("MOCK_KEEPALIVE", "1") != "0"
IDLE_TIMEOUT_S = float(os.environ.get("MOCK_IDLE_TIMEOUT_S", "30"))
_CODE_RE = re.compile(r"code(?: is)?[:\s]+([A-Za-z0-9]{4,8})\b")

_lock = threading.Lock()
_records: deque = deque(maxlen=20000)  # recent records only (admin/messages)
_accepted_index: dict[int, int] = {}  # hash((to, text)) -> first accepted record id
_code_msgs: dict[str, dict] = {}  # to -> latest accepted code-bearing record (OTP lookup)
_stats = {"total": 0, "accepted": 0, "duplicates": 0}
_by_mode: Counter = Counter()
_record_fh = None
_seq = 0
_state = {"mode": "accept", "match_to": None, "count": None, "delay_ms": 0}
_latency = {"base_ms": 30, "jitter_ms": 20}
_sms_servers: dict[int, object] = {}


def _index(entry: dict) -> None:
    """Updates counters/indexes for one record (caller holds _lock)."""
    _stats["total"] += 1
    _by_mode[entry.get("mode")] += 1
    if entry.get("accepted"):
        _stats["accepted"] += 1
        k = hash((entry["to"], entry["text"]))
        first = _accepted_index.get(k)
        if first is not None:
            entry["duplicate_of"] = first
            _stats["duplicates"] += 1
        else:
            entry.setdefault("duplicate_of", None)
            _accepted_index[k] = entry["id"]
        if _CODE_RE.search(entry["text"] or ""):
            _code_msgs[entry["to"]] = entry
    else:
        entry.setdefault("duplicate_of", None)
    _records.append(entry)


def _load_records() -> None:
    global _seq
    if not os.path.exists(RECORD_PATH):
        return
    with open(RECORD_PATH) as f:
        for line in f:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            e.pop("duplicate_of", None)
            _index(e)
            _seq = max(_seq, e["id"])


def _record(entry: dict) -> dict:
    global _seq, _record_fh
    with _lock:
        _seq += 1
        now = time.time()
        entry["id"] = _seq
        entry["ts"] = time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(now))
        entry["ts_ms"] = round(now * 1000, 3)
        _index(entry)
        if _record_fh is None:
            _record_fh = open(RECORD_PATH, "a", buffering=1)
        _record_fh.write(json.dumps(entry) + "\n")
    return entry


def _rule_for(to: str) -> str:
    with _lock:
        mt = _state["match_to"]
        if mt and not to.startswith(mt):
            return "accept"
        mode = _state["mode"]
        if _state["count"] is not None:
            if _state["count"] <= 0:
                return "accept"
            _state["count"] -= 1
        return mode


class SendSmsHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = IDLE_TIMEOUT_S  # idle keep-alive connections are closed by the server

    def log_message(self, *_args):  # quiet: records are the log
        pass

    def _reply(self, status: int, body: str) -> None:
        data = body.encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(data)))
        if not KEEPALIVE:
            self.send_header("Connection", "close")
            self.close_connection = True
        self.end_headers()
        self.wfile.write(data)

    def setup(self):
        super().setup()
        with _conn_lock:
            _open_conns.add(self.connection)

    def finish(self):
        with _conn_lock:
            _open_conns.discard(self.connection)
        super().finish()

    def do_GET(self):  # noqa: N802
        recv_ms = round(time.time() * 1000, 3)  # arrival, before simulated latency (TPS measurement)
        u = urlparse(self.path)
        if u.path != "/cgi-bin/sendsms":
            return self._reply(404, "Unknown request")
        q = {k: v[0] for k, v in parse_qs(u.query, keep_blank_values=True).items()}
        to, text, sender = q.get("to", ""), q.get("text", ""), q.get("from", "")
        port = self.server.server_address[1]

        time.sleep(max(0, _latency["base_ms"] + random.uniform(-1, 1) * _latency["jitter_ms"]) / 1000)

        if q.get("username") != USERNAME or q.get("password") != PASSWORD:
            _record({"port": port, "from": sender, "to": to, "text": text, "mode": "auth_check",
                     "http_status": 403, "accepted": False})
            return self._reply(403, "Authorization failed for sendsms")
        if not to:
            return self._reply(400, "Missing receiver number, rejected")

        mode = _rule_for(to)
        if mode == "outage":
            mode = "reset_no_accept"  # request reached a connection that is going down
        base = {"port": port, "from": sender, "to": to, "text": text, "mode": mode, "recv_ms": recv_ms}
        if mode == "reject":
            _record({**base, "http_status": 400, "accepted": False})
            return self._reply(400, "3: Rejected by mock (permanent)")
        if mode == "auth_fail":
            _record({**base, "http_status": 403, "accepted": False})
            return self._reply(403, "Authorization failed for sendsms")
        if mode == "http_500":
            _record({**base, "http_status": 500, "accepted": False})
            return self._reply(500, "Internal error")
        if mode == "queued":
            _record({**base, "http_status": 202, "accepted": True})
            return self._reply(202, "3: Queued for later delivery")
        if mode == "reset_no_accept":
            _record({**base, "http_status": None, "accepted": False})
            try:
                self.connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            self.close_connection = True
            return None
        if mode == "http_503":
            _record({**base, "http_status": 503, "accepted": False})
            return self._reply(503, "4: Queue full, try later")
        if mode == "unexpected_body":
            _record({**base, "http_status": 200, "accepted": False})
            return self._reply(200, "<html>mock: something unexpected</html>")
        if mode == "read_timeout":
            _record({**base, "http_status": None, "accepted": False})
            time.sleep(60)
            return self.close_connection
        if mode == "accept_then_drop":
            # The message *is* accepted (counts toward duplicates), but the
            # client never learns it - the classic "lost response" case.
            _record({**base, "http_status": None, "accepted": True})
            try:
                self.connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            self.close_connection = True
            return None
        if mode == "delay":
            time.sleep(_state.get("delay_ms", 0) / 1000)
        _record({**base, "http_status": 202, "accepted": True})
        return self._reply(202, "0: Accepted for delivery")


def _start_sms_listener(port: int) -> None:
    srv = ThreadingHTTPServer(("0.0.0.0", port), SendSmsHandler)
    srv.daemon_threads = True
    _sms_servers[port] = srv
    threading.Thread(target=srv.serve_forever, daemon=True).start()


def _stop_sms_listeners() -> None:
    for port, srv in list(_sms_servers.items()):
        if isinstance(srv, ThreadingHTTPServer):
            srv.shutdown()
            srv.server_close()
        else:  # blackhole socket(s)
            for s in srv:
                s.close()
        del _sms_servers[port]


def _start_blackhole(port: int) -> None:
    """Listening socket with backlog 0 that never accept()s; we fill its
    queue with our own connections so further SYNs are dropped and the
    client experiences a genuine TCP connect timeout."""
    ls = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    ls.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    ls.bind(("0.0.0.0", port))
    ls.listen(0)
    fillers = []
    for _ in range(4):
        c = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        c.setblocking(False)
        try:
            c.connect(("127.0.0.1", port))
        except (BlockingIOError, OSError):
            pass
        fillers.append(c)
    _sms_servers[port] = [ls, *fillers]


_open_conns: set = set()
_conn_lock = threading.Lock()


def _drop_established() -> int:
    with _conn_lock:
        conns = list(_open_conns)
    for c in conns:
        try:
            c.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
    return len(conns)


def _apply_listener_mode(mode: str) -> None:
    _stop_sms_listeners()
    if mode == "outage":
        _drop_established()
    for p in SMS_PORTS:
        if mode in ("connection_refused", "outage"):
            continue
        if mode == "connect_timeout":
            _start_blackhole(p)
        else:
            _start_sms_listener(p)


_otlp: deque = deque(maxlen=2000)


class AdminHandler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def _json(self, status: int, obj) -> None:
        data = json.dumps(obj, indent=1).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _authorized(self) -> bool:
        if not ADMIN_TOKEN or self.headers.get("X-Mock-Admin-Token") != ADMIN_TOKEN:
            self._json(401, {"error": "missing or invalid X-Mock-Admin-Token"})
            return False
        return True

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}")

    def do_GET(self):  # noqa: N802
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        path = u.path.removeprefix("/__mock-kannel")
        if path == "/healthz":
            return self._json(200, {"ok": True, "mode": _state["mode"], "listeners": sorted(_sms_servers)})
        if not self._authorized():
            return None
        if path == "/admin/messages":
            to, limit = q.get("to"), int(q.get("limit", 50))
            with _lock:
                rows = [r for r in reversed(_records) if not to or r["to"] == to][:limit]
            return self._json(200, rows)
        if path == "/admin/otp":
            to = q.get("to", "")
            r = _code_msgs.get(to)
            if r is not None:
                # The engine's OTPs are short alphanumeric codes ("... code is 1T30.").
                m = _CODE_RE.search(r["text"])
                return self._json(200, {"to": to, "code": m.group(1), "message_id": r["id"], "ts": r["ts"]})
            return self._json(404, {"error": "no code-bearing message for that recipient"})
        if path == "/admin/stats":
            with _lock:
                out = {**_stats, "by_mode": dict(_by_mode), "last_id": _seq}
            return self._json(200, {**out, "scenario": _state, "latency": _latency, "keepalive": KEEPALIVE})
        if path == "/admin/scenario":
            return self._json(200, _state)
        if path == "/admin/otlp":
            with _lock:
                rows = list(reversed(_otlp))[: int(q.get("limit", 100))]
            return self._json(200, rows)
        return self._json(404, {"error": "unknown"})

    def do_POST(self):  # noqa: N802
        path = urlparse(self.path).path.removeprefix("/__mock-kannel")
        if path == "/v1/logs":  # mock OTLP/HTTP JSON logs receiver (staging alerts)
            body = self._body()
            for rl in body.get("resourceLogs", []):
                for sl in rl.get("scopeLogs", []):
                    for rec in sl.get("logRecords", []):
                        attrs = {a["key"]: a["value"].get("stringValue") for a in rec.get("attributes", [])}
                        with _lock:
                            _otlp.append({"ts": time.time(), "severity": rec.get("severityText"),
                                          "body": rec.get("body", {}).get("stringValue"), **attrs})
            return self._json(200, {"partialSuccess": {}})
        if not self._authorized():
            return None
        body = self._body()
        if path == "/admin/scenario":
            mode = body.get("mode", "accept")
            prev = _state["mode"]
            with _lock:
                _state.update(mode=mode, match_to=body.get("match_to"), count=body.get("count"),
                              delay_ms=int(body.get("delay_ms", 0)))
            listener_modes = ("connection_refused", "connect_timeout", "outage")
            if mode in listener_modes or prev in listener_modes:
                _apply_listener_mode(mode)
            return self._json(200, _state)
        if path == "/admin/latency":
            _latency.update(base_ms=float(body.get("base_ms", 30)), jitter_ms=float(body.get("jitter_ms", 20)))
            return self._json(200, _latency)
        if path == "/admin/reset":
            global _seq, _record_fh
            with _lock:
                _records.clear()
                _accepted_index.clear()
                _code_msgs.clear()
                _by_mode.clear()
                _stats.update(total=0, accepted=0, duplicates=0)
                _seq = 0
                if _record_fh is not None:
                    _record_fh.close()
                    _record_fh = None
                open(RECORD_PATH, "w").close()
                _state.update(mode="accept", match_to=None, count=None, delay_ms=0)
            _apply_listener_mode("accept")
            return self._json(200, {"reset": True})
        return self._json(404, {"error": "unknown"})


def main() -> None:
    os.makedirs(os.path.dirname(RECORD_PATH), exist_ok=True)
    _load_records()
    _apply_listener_mode("accept")
    print(f"mock-kannel: sendsms on {SMS_PORTS}, admin on {ADMIN_PORT}; no upstream, never forwards", flush=True)
    ThreadingHTTPServer(("0.0.0.0", ADMIN_PORT), AdminHandler).serve_forever()


if __name__ == "__main__":
    main()
