#!/usr/bin/env python3
"""Demo app: one image, several roles, all activity is meant to be traced.

Roles: traffic-gen, load-gen, api-gateway, worker, egress-client, internet.
"""
import json
import os
import random
import signal
import subprocess
import sys
import threading
import time
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

VALKEY_HOST = os.environ.get("VALKEY_HOST", "valkey-queue")
POSTGRES_HOST = os.environ.get("POSTGRES_HOST", "postgres-db")
GATEWAY_URL = os.environ.get("GATEWAY_URL", "http://api-gateway:8080/jobs")
SINK_URL = os.environ.get("SINK_URL", "http://wan-sink:8443/")
JOBS_DIR = "/tmp/jobs"
QUEUE_KEY = "jobs"
RESULTS_KEY = "results"
QUEUE_LENGTH = 100


def log(role, msg):
    print(f"{time.strftime('%H:%M:%S')} [{role}] {msg}", flush=True)


def sleep(seconds, jitter=0.25):
    time.sleep(seconds + random.uniform(0.0, jitter))


# --- backing services -------------------------------------------------------
# Reuse persistent/pooled connections (auto-reconnecting on error) so Valkey
# and Postgres produce long-lived TCP edges alongside short-lived HTTP calls,
# while a missing DB breaks arrows instead of crash-looping sibling containers.

_valkey_client = None
_valkey_lock = threading.Lock()
_pg_local = threading.local()


def valkey():
    global _valkey_client
    if _valkey_client is None:
        with _valkey_lock:
            if _valkey_client is None:
                import redis

                _valkey_client = redis.Redis(
                    host=VALKEY_HOST, port=6379, socket_connect_timeout=2,
                    socket_timeout=5, decode_responses=True,
                )
    return _valkey_client


def _pg_close():
    conn = getattr(_pg_local, "conn", None)
    _pg_local.conn = None
    if conn is not None:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass


def postgres():
    conn = getattr(_pg_local, "conn", None)
    if conn is None:
        import pg8000.dbapi

        conn = pg8000.dbapi.connect(
            host=POSTGRES_HOST, port=5432, user="postgres", database="postgres",
            timeout=3,
        )
        _pg_local.conn = conn
    return conn


def ensure_schema():
    try:
        conn = postgres()
        cur = conn.cursor()
        cur.execute(
            "CREATE TABLE IF NOT EXISTS jobs ("
            "id text primary key, status text, created timestamptz default now())"
        )
        conn.commit()
        cur.close()
    except Exception as exc:  # noqa: BLE001 - retried by the caller's loop
        _pg_close()
        log("db", f"schema: {exc}")
        return False
    return True


def db_execute(sql, params=()):
    for attempt in (0, 1):
        try:
            conn = postgres()
            cur = conn.cursor()
            cur.execute(sql, params)
            conn.commit()
            cur.close()
            return True
        except Exception as exc:  # noqa: BLE001
            _pg_close()
            log("db", f"{exc}")
            # A reset recreates the database empty; seed it and retry once.
            if attempt or not ensure_schema():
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
        try:
            client = valkey()
            client.rpush(QUEUE_KEY, json.dumps(job))
            client.ltrim(QUEUE_KEY, -QUEUE_LENGTH, -1)
        except Exception as exc:  # noqa: BLE001
            log(self.role, f"valkey: {exc}")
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
        try:
            item = valkey().brpop(QUEUE_KEY, 5)
        except Exception as exc:  # noqa: BLE001
            log("worker", f"valkey: {exc}")
            sleep(2.0)
            continue
        if not item:
            continue
        try:
            job = json.loads(item[1])
        except ValueError:
            continue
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
            continue
        db_execute("UPDATE jobs SET status = %s WHERE id = %s", ("done", job_id))
        try:
            valkey().rpush(RESULTS_KEY, job_id)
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


def main():
    role = sys.argv[1] if len(sys.argv) > 1 else "worker"
    if role not in ROLES:
        print(f"unknown role {role!r}, expected one of {', '.join(ROLES)}",
              file=sys.stderr)
        return 2
    signal.signal(signal.SIGTERM, lambda *_: os._exit(0))
    ROLES[role]()
    return 0


if __name__ == "__main__":
    sys.exit(main())
