"""Integration tests: real app, real parsers, recorded fixtures."""
import asyncio
import ipaddress
import json

from conftest import demo, drain, fixture, fixture_lines

from backend.config import compute_cap, parse_memtotal_mb

WORKER = "eb661adea21f8f22d04b34cd87d30497b8faca012f56b75ba447ed25748ff690"
SERVER = "e31398d8b06b546f712d8eb627c724458213d2305cc3809d58f5f1942ce06079"


def test_memory_cap_derivation():
    memtotal = parse_memtotal_mb(fixture("proc_meminfo.txt"))
    assert memtotal == 4096
    assert compute_cap(memtotal, ipaddress.ip_network("10.89.0.0/24")) == 4
    assert compute_cap(2048, ipaddress.ip_network("10.89.0.0/24")) == 0
    assert compute_cap(65536, ipaddress.ip_network("10.89.0.0/30")) == 0


def test_feed_throttle():
    from backend.i18n import I18n
    from backend.state import Container, State

    state = State(I18n("none"), cap=0, edge_ttl=1.0, throttle=0.8,
                  feed_gap=0.3)
    container = Container(id="a" * 64, name="worker", image="img",
                          role="worker", ip="10.89.0.2")
    state.sync([container])

    assert state.feed("openat", container.id, 100.0, meta="a")
    # Same key inside its own interval.
    assert state.feed("openat", container.id, 100.7, meta="b") is None
    # Different key, but inside the global gap since the last accepted entry.
    assert state.feed("exec", container.id, 100.2, meta="c") is None
    # Lifecycle categories bypass both feed_gap and per-key throttle.
    assert state.feed("create", container.id, 100.2, meta="img")
    assert state.feed("delete", container.id, 100.2, meta="img")
    assert state.feed("exec", container.id, 100.4, meta="d")


def test_index_page(tmp_path):
    asyncio.run(_index_page(tmp_path))


async def _index_page(tmp_path):
    async with demo(tmp_path) as (backend, client, fake):
        response = await client.get("/")
        assert response.status == 200
        page = await response.text()
        assert '<span class="i18n-secondary" lang="ja">' in page
        assert "eBPF イベント" in page
        assert '<option value="random">Random / ランダム</option>' in page
        assert '<option value="worker">Worker / ワーカー</option>' in page
        assert ('<option value="queue">Valkey queue / Valkey キュー</option>'
                in page)
        assert ('<option value="database">Postgres database / '
                'Postgres データベース</option>') in page
        assert 'data-category="openat"' in page
        assert 'data-category="exec"' in page
        assert 'data-category="delete"' in page

        styles = await client.get("/static/styles.css")
        assert styles.status == 200
        assert styles.content_type == "text/css"

    async with demo(tmp_path / "english", lang="none") as (backend, client, fake):
        page = await (await client.get("/")).text()
        assert 'lang="ja"' not in page
        assert "Worker" in page and "ワーカー" not in page


def test_events_feed(tmp_path):
    asyncio.run(_events_feed(tmp_path))


async def _events_feed(tmp_path):
    async with demo(tmp_path) as (backend, client, fake):
        ws = await client.ws_connect("/events")
        snapshot = await ws.receive_json()
        assert snapshot["type"] == "snapshot"
        by_name = {container["name"]: container
                   for container in snapshot["containers"]}
        assert {"rec-server", "rec-worker", "api-gateway", "wan-sink",
                "image-worker-1", "valkey-queue", "postgres-db",
                "traffic-gen"} <= set(by_name)
        assert by_name["rec-worker"]["role_label"]["secondary"] == "ワーカー"
        assert by_name["wan-sink"]["role_label"]["primary"] == "Internet"

        for line in fixture_lines("trace_open.jsonl"):
            await backend.ingest("trace_open", line)
        messages = await drain(ws)
        opens = [m for m in messages
                 if m.get("type") == "ebpf" and m["category"] == "openat"]
        assert opens
        assert all(m["meta"].startswith("/tmp/jobs/") for m in opens)
        assert all(m["container_name"] == "rec-worker" for m in opens)
        assert not any("ld.so.cache" in (m.get("meta") or "") for m in messages)

        for line in fixture_lines("trace_exec.jsonl"):
            await backend.ingest("trace_exec", line)
        messages = await drain(ws)
        execs = [m for m in messages
                 if m.get("type") == "ebpf" and m["category"] == "exec"]
        assert execs
        assert all("\u00a0" not in m["meta"] for m in execs)
        assert any(m["meta"] == "/usr/bin/sha256sum /tmp/jobs/img_1.dat"
                   for m in execs)

        for line in fixture_lines("trace_tcp.jsonl"):
            await backend.ingest("trace_tcp", line)
        messages = await drain(ws)
        tcp = [m for m in messages
               if m.get("type") == "ebpf" and m["category"] in ("tcp", "close")]
        assert any(m["category"] == "tcp" and m["src"] == "rec-worker"
                   and m["dst"] == "rec-server" and m["port"] == 8080
                   for m in tcp)

        for kind in ("connect", "close"):
            dropped = {
                "type": kind,
                "src": {"addr": "10.89.0.3", "port": 40000},
                "dst": {"addr": "10.89.0.1", "port": 53},
                "runtime": {"containerId": WORKER},
            }
            await backend.ingest("trace_tcp", json.dumps(dropped))
        assert await drain(ws, seconds=0.1) == []

        response = await client.post("/container", json={"template": "worker"})
        assert response.status == 201
        created = await response.json()
        messages = await drain(ws)
        assert any(m["type"] == "container_create"
                   and m["container"]["id"] == created["id"] for m in messages)
        assert any(m.get("category") == "create"
                   and m["container_name"] == created["name"] for m in messages)
        await ws.close()


def test_traffic(tmp_path):
    asyncio.run(_traffic(tmp_path))


async def _traffic(tmp_path):
    async with demo(tmp_path) as (backend, client, fake):
        ws = await client.ws_connect("/traffic")
        snapshot = await ws.receive_json()
        assert snapshot == {"type": "snapshot", "links": []}

        for line in fixture_lines("trace_tcp.jsonl"):
            await backend.ingest("trace_tcp", line)
        messages = await drain(ws)
        connects = [m for m in messages if m["type"] == "connect"]
        assert any(m["src"] == WORKER and m["dst"] == SERVER and m["port"] == 8080
                   for m in connects)

        for line in fixture_lines("top_tcp.jsonl"):
            await backend.ingest("top_tcp", line)
        messages = await drain(ws)
        packets = [m for m in messages if m["type"] == "packet"]
        assert any(m["src"] == WORKER and m["dst"] == SERVER
                   and m["bytes"] == 1152 for m in packets)

        for line in fixture_lines("trace_tcp_egress_derived.jsonl"):
            await backend.ingest("trace_tcp", line)
        for line in fixture_lines("top_tcp_egress_derived.jsonl"):
            await backend.ingest("top_tcp", line)
        messages = await drain(ws)
        outbound = [m for m in messages if m["type"] == "packet"
                    and m["src"] == WORKER and m["dst"] == "internet"]
        inbound = [m for m in messages if m["type"] == "packet"
                   and m["src"] == "internet" and m["dst"] == WORKER]
        assert outbound and outbound[0]["bytes"] == 1300
        assert inbound and inbound[0]["bytes"] == 1000
        assert any(m["type"] == "connect" and m["dst"] == "internet"
                   for m in messages)

        gateway = {"src": {"addr": "10.89.0.3", "port": 40000},
                   "dst": {"addr": "10.89.0.1", "port": 53},
                   "sent_raw": 90, "received_raw": 90}
        def edges():
            return {(link["src"], link["dst"], link["port"])
                    for link in backend.state.links()}

        before = edges()
        await backend.ingest("top_tcp", json.dumps([gateway]))
        assert edges() == before

        await asyncio.sleep(backend.state.edge_ttl + 0.05)
        await backend.tick()
        messages = await drain(ws)
        assert any(m["type"] == "disconnect" for m in messages)

        for line in fixture_lines("top_tcp.jsonl"):
            await backend.ingest("top_tcp", line)
        await drain(ws)
        response = await client.delete("/container/" + SERVER)
        assert response.status == 204
        messages = await drain(ws)
        assert any(m["type"] == "disconnect"
                   and SERVER in (m["src"], m["dst"]) for m in messages)
        await ws.close()


def test_lifecycle(tmp_path):
    asyncio.run(_lifecycle(tmp_path))


async def _lifecycle(tmp_path):
    async with demo(tmp_path) as (backend, client, fake):
        postgres = next(spec for spec in fake.create_requests
                        if spec["name"] == "postgres-db")
        assert postgres["resource_limits"]["memory"]["limit"] == 256 * 1024 * 1024
        assert postgres["mounts"][0]["destination"] == "/var/lib/pgsql/data"
        assert postgres["env"]["POSTGRES_HOST_AUTH_METHOD"] == "trust"
        worker = next(spec for spec in fake.create_requests
                      if spec["name"] == "image-worker-1")
        assert worker["resource_limits"]["memory"]["limit"] == 128 * 1024 * 1024
        assert worker["labels"]["com.suse.ebpf-demo"] == "true"
        assert worker["labels"]["com.suse.ebpf-demo.role"] == "worker"
        assert worker["networks"] == {"ebpf-demo": {}}
        backend.state.cap = backend.state.spawned() + 5
        response = await client.post("/container", json={"template": "load-gen"})
        assert response.status == 201
        created = await response.json()
        assert created["name"].startswith("traffic-gen-")
        assert created["role"] == "load-gen"
        spec = fake.create_requests[-1]
        assert spec["command"] == ["python3", "/app/app.py", "load-gen"]

        response = await client.post("/container", json={"template": "queue"})
        assert response.status == 201
        queue = await response.json()
        assert queue["name"] == "valkey-queue-1"
        assert queue["role"] == "queue"
        spec = fake.create_requests[-1]
        assert spec["image"] == "registry.suse.com/suse/valkey:8.0"
        assert spec["resource_limits"]["memory"]["limit"] == 128 * 1024 * 1024
        assert "command" not in spec

        response = await client.post("/container", json={"template": "database"})
        assert response.status == 201
        database = await response.json()
        assert database["name"] == "postgres-db-1"
        assert database["role"] == "database"
        spec = fake.create_requests[-1]
        assert spec["image"] == "registry.suse.com/suse/postgres:18"
        assert spec["resource_limits"]["memory"]["limit"] == 256 * 1024 * 1024
        assert spec["env"]["POSTGRES_HOST_AUTH_METHOD"] == "trust"
        assert spec["mounts"][0]["destination"] == "/var/lib/pgsql/data"

        response = await client.post("/container")
        assert response.status == 201
        assert (await response.json())["role"] == "worker"

        response = await client.post("/container", json={"template": "random"})
        assert response.status == 201
        assert (await response.json())["role"] in {
            "worker", "load-gen", "queue", "database"
        }

        response = await client.post("/container", json={"template": "worker"})
        assert response.status == 429

        response = await client.post("/container", json={"template": "nope"})
        assert response.status == 400

        response = await client.delete("/container/" + SERVER)
        assert response.status == 204
        ident, query = fake.delete_requests[-1]
        assert query == {"force": "true", "timeout": "1", "v": "true"}

        internet = next(c.id for c in backend.state.containers.values()
                        if c.role == "internet")
        assert (await client.delete("/container/" + internet)).status == 404
        assert (await client.delete("/container/" + "0" * 64)).status == 404

        response = await client.post("/reset")
        assert response.status == 200
        names = {c.name for c in backend.state.containers.values()}
        assert names == {"wan-sink", "valkey-queue", "postgres-db",
                         "api-gateway", "image-worker-1", "traffic-gen"}

        results = await asyncio.gather(client.post("/reset"),
                                       client.post("/reset"))
        assert [r.status for r in results] == [200, 200]
        assert len(fake.inventory) == 6
