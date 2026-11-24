#!/usr/bin/env python3
"""Demo app: one image, several roles, all activity is meant to be traced.

Roles: traffic-gen, load-gen, api-gateway, worker, egress-client, internet.
"""
import json
import os
import random
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# Name bases: extra instances are spawned as <base>-<n> (see peers()).
VALKEY_BASE = os.environ.get("VALKEY_HOST", "valkey-queue")
POSTGRES_BASE = os.environ.get("POSTGRES_HOST", "postgres-db")
GATEWAY_URL = os.environ.get("GATEWAY_URL", "http://api-gateway:8080/jobs")
SINK_URL = os.environ.get("SINK_URL", "http://wan-sink:8443/")
JOBS_DIR = "/tmp/jobs"
QUEUE_KEY = "jobs"
RESULTS_KEY = "results"
QUEUE_LENGTH = 100
PEER_LIMIT = 8
DISCOVERY_INTERVAL = 10.0


def log(role, msg):
    print(f"{time.strftime('%H:%M:%S')} [{role}] {msg}", flush=True)


def sleep(seconds, jitter=0.25):
    time.sleep(seconds + random.uniform(0.0, jitter))


# --- peer discovery ---------------------------------------------------------
# Extra queue and database instances are spawned through POST /container as
# <base>-<n>. They are resolved in a background thread, so a slow or
# unreachable resolver never delays the request path, and only one lookup past
# the highest instance seen can fail per cycle.

_peers = {VALKEY_BASE: [VALKEY_BASE], POSTGRES_BASE: [POSTGRES_BASE]}
_peers_seen = {VALKEY_BASE: 0, POSTGRES_BASE: 0}
_peers_lock = threading.Lock()


def peers(base):
    with _peers_lock:
        return list(_peers.get(base) or [base])


def drop_peer(base, host):
    """A dead instance must not stall requests until the next discovery cycle."""
    with _peers_lock:
        hosts = _peers.get(base)
        if hosts and host in hosts:
            hosts.remove(host)


def _probe(base):
    hosts, seen = [base], _peers_seen[base]
    index = 1
    limit = min(PEER_LIMIT, seen + 1)
    while index <= limit:
        name = f"{base}-{index}"
        try:
            socket.getaddrinfo(name, None, proto=socket.IPPROTO_TCP)
        except OSError:
            index += 1
            continue
        hosts.append(name)
        seen = max(seen, index)
        limit = min(PEER_LIMIT, seen + 1)
        index += 1
    _peers_seen[base] = seen
    return hosts


def _discover():
    while True:
        for base in (VALKEY_BASE, POSTGRES_BASE):
            found = _probe(base)
            with _peers_lock:
                _peers[base] = found
        time.sleep(DISCOVERY_INTERVAL)


# --- backing services -------------------------------------------------------
# Connections are cached per host so Valkey keeps a long-lived TCP edge and a
# missing instance breaks an arrow instead of crash-looping a sibling role.

_valkey_clients = {}
_valkey_lock = threading.Lock()
_pg_local = threading.local()


def valkey(host):
    with _valkey_lock:
        client = _valkey_clients.get(host)
        if client is None:
            import redis

            client = redis.Redis(
                host=host, port=6379, socket_connect_timeout=2,
                socket_timeout=5, decode_responses=True,
            )
            _valkey_clients[host] = client
        return client


def _pg_conns():
    conns = getattr(_pg_local, "conns", None)
    if conns is None:
        conns = {}
        _pg_local.conns = conns
    return conns


def postgres(host):
    conns = _pg_conns()
    conn = conns.get(host)
    if conn is None:
        import pg8000.dbapi

        conn = pg8000.dbapi.connect(
            host=host, port=5432, user="postgres", database="postgres",
            timeout=3,
        )
        conns[host] = conn
    return conn


def _pg_close(host):
    conn = _pg_conns().pop(host, None)
    if conn is not None:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass


def _ensure_schema(host):
    try:
        conn = postgres(host)
        cur = conn.cursor()
        cur.execute(
            "CREATE TABLE IF NOT EXISTS jobs ("
            "id text primary key, status text, created timestamptz default now())"
        )
        conn.commit()
        cur.close()
    except Exception as exc:  # noqa: BLE001 - retried by the caller's loop
        _pg_close(host)
        log("db", f"schema {host}: {exc}")
        return False
    return True


def ensure_schema():
    for host in peers(POSTGRES_BASE):
        _ensure_schema(host)


def db_execute(sql, params=()):
    host = random.choice(peers(POSTGRES_BASE))
    for attempt in (0, 1):
        try:
            conn = postgres(host)
            cur = conn.cursor()
            cur.execute(sql, params)
            conn.commit()
            cur.close()
            return True
        except Exception as exc:  # noqa: BLE001
            _pg_close(host)
            log("db", f"{exc}")
            drop_peer(POSTGRES_BASE, host)
            # A reset or a fresh instance starts empty; seed it and retry once.
            if attempt or not _ensure_schema(host):
                return False
    return False


# --- HTTP helpers -----------------------------------------------------------

def http_get(url, timeout=3):
    req = urllib.request.Request(url, headers={"Connection": "close"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def http_post(url, payload, timeout=3):
    data = json.dumps(payload).encode()
    req = urllib.request.Request(
        url, data=data,
        headers={"Content-Type": "application/json", "Connection": "close"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    role = "http"

    def log_message(self, fmt, *args):  # keep the container logs readable
        pass

    def _send(self, code, body, content_type="text/plain"):
        body = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True

    def do_GET(self):
        self._send(200, f"{self.role} ok\n")

    def do_POST(self):
        self._send(200, "ok\n")


class GatewayHandler(Handler):
    role = "api-gateway"

    def do_GET(self):
        self._send(200, "api-gateway ok\n")

    def do_POST(self):
        if not self.path.startswith("/jobs"):
            self._send(404, "not found\n")
            return
        job = {
            "id": uuid.uuid4().hex[:8],
            "size": random.randint(4096, 32768),
        }
        host = random.choice(peers(VALKEY_BASE))
        try:
            client = valkey(host)
            client.rpush(QUEUE_KEY, json.dumps(job))
            client.ltrim(QUEUE_KEY, -QUEUE_LENGTH, -1)
        except Exception as exc:  # noqa: BLE001
            log(self.role, f"valkey {host}: {exc}")
            drop_peer(VALKEY_BASE, host)
            self._send(503, "queue unavailable\n")
            return
        db_execute(
            "INSERT INTO jobs (id, status) VALUES (%s, %s) ON CONFLICT DO NOTHING",
            (job["id"], "queued"),
        )
        self._send(200, json.dumps({"id": job["id"]}),
                   content_type="application/json")


# --- roles ------------------------------------------------------------------

def traffic_gen(role="traffic-gen", interval=1.5):
    log(role, f"posting jobs to {GATEWAY_URL}")
    while True:
        try:
            http_post(GATEWAY_URL, {"source": role})
        except Exception as exc:  # noqa: BLE001
            log(role, f"{exc}")
            sleep(2.0)
            continue
        sleep(interval)


def api_gateway():
    ensure_schema()
    server = ThreadingHTTPServer(("0.0.0.0", 8080), GatewayHandler)
    server.daemon_threads = True
    log("api-gateway", "listening on :8080")
    server.serve_forever()


def worker():
    os.makedirs(JOBS_DIR, exist_ok=True)
    ensure_schema()
    log("worker", "waiting for jobs")
    while True:
        hosts = peers(VALKEY_BASE)
        random.shuffle(hosts)
        jobs = []
        for host in hosts:
            try:
                item = valkey(host).rpop(QUEUE_KEY)
            except Exception as exc:  # noqa: BLE001
                log("worker", f"valkey {host}: {exc}")
                drop_peer(VALKEY_BASE, host)
                continue
            if item:
                jobs.append((host, item))
        if not jobs:
            # Polling every queue keeps each queue's TCP edge alive.
            time.sleep(0.5)
            continue
        for host, item in jobs:
            _process(host, item)


def _process(host, item):
    try:
        job = json.loads(item)
    except ValueError:
        return
    job_id = job.get("id", uuid.uuid4().hex[:8])
    path = f"{JOBS_DIR}/img_{job_id}.dat"
    try:
        with open(path, "wb") as handle:
            handle.write(b"suse-ebpf-demo-" * 64)
        subprocess.run(
            ["/usr/bin/sha256sum", path],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        os.unlink(path)
    except Exception as exc:  # noqa: BLE001
        log("worker", f"file: {exc}")
        return
    db_execute("UPDATE jobs SET status = %s WHERE id = %s", ("done", job_id))
    try:
        valkey(host).rpush(RESULTS_KEY, job_id)
    except Exception as exc:  # noqa: BLE001
        log("worker", f"valkey: {exc}")
    sleep(0.4)


def egress_client():
    log("egress-client", f"talking to {SINK_URL}")
    while True:
        try:
            http_get(SINK_URL)
        except Exception as exc:  # noqa: BLE001
            log("egress-client", f"{exc}")
        sleep(2.0)


def internet():
    server = ThreadingHTTPServer(("0.0.0.0", 8443), Handler)
    server.daemon_threads = True
    log("internet", "listening on :8443")
    server.serve_forever()


ROLES = {
    "traffic-gen": traffic_gen,
    "load-gen": lambda: traffic_gen("load-gen", interval=1.0),
    "api-gateway": api_gateway,
    "worker": worker,
    "egress-client": egress_client,
    "internet": internet,
}

# Only these roles talk to the queue and database instances.
DISCOVERING_ROLES = {"api-gateway", "worker"}


def main():
    role = sys.argv[1] if len(sys.argv) > 1 else "worker"
    if role not in ROLES:
        print(f"unknown role {role!r}, expected one of {', '.join(ROLES)}",
              file=sys.stderr)
        return 2
    signal.signal(signal.SIGTERM, lambda *_: os._exit(0))
    if role in DISCOVERING_ROLES:
        threading.Thread(target=_discover, daemon=True).start()
    ROLES[role]()
    return 0


if __name__ == "__main__":
    sys.exit(main())
