"""Integration tests: real app, real parsers, recorded fixtures."""
import asyncio
import ipaddress
import json
import os
import stat
import sys
import time

import pytest
from conftest import demo, fixture, fixture_lines, recv_idle, recv_until

from backend.app import MAX_META, QUEUE_SIZE, Client, Hub
from backend.config import CORE_IMAGES, Settings, compute_cap, parse_memtotal_mb
from backend.i18n import I18n
from backend.ig_tracer import IgTracer, gadget_tag
from backend.podman import PodmanError
from backend.state import Container, State

WORKER = "eb661adea21f8f22d04b34cd87d30497b8faca012f56b75ba447ed25748ff690"
SERVER = "e31398d8b06b546f712d8eb627c724458213d2305cc3809d58f5f1942ce06079"
CONCRETE_ROLES = {"worker", "load-gen", "queue", "database"}


def test_memory_cap_derivation():
    memtotal = parse_memtotal_mb(fixture("proc_meminfo.txt"))
    assert memtotal == 4096
    assert compute_cap(memtotal, ipaddress.ip_network("10.89.0.0/24")) == 4
    assert compute_cap(2048, ipaddress.ip_network("10.89.0.0/24")) == 0
    assert compute_cap(65536, ipaddress.ip_network("10.89.0.0/30")) == 0
    # /28 has 16 - 3 = 13 usable IPs -> at most 7 spawned above 6 core.
    assert compute_cap(8192, ipaddress.ip_network("10.89.0.0/28")) == 7
    assert compute_cap(4096, ipaddress.ip_network("10.89.0.0/28")) == 4
    with pytest.raises(ValueError, match="MemTotal"):
        parse_memtotal_mb("MemFree: 1024 kB\n")


def test_feed_throttle():
    state = State(I18n("none"), cap=0, edge_ttl=5.0, throttle=0.8,
                  feed_gap=0.3)
    c1 = Container(id="a" * 64, name="worker-1", image="img",
                   role="worker", ip="10.89.0.2")
    c2 = Container(id="b" * 64, name="worker-2", image="img",
                   role="worker", ip="10.89.0.3")
    state.sync([c1, c2])

    # Fresh state accepts relative timestamp 0.0.
    assert state.feed("openat", c1.id, 0.0, meta="zero")

    # Monotonic progression from 100.0.
    assert state.feed("openat", c1.id, 100.0, meta="a")
    # Different category is not starved by another category's feed_gap.
    assert state.feed("exec", c1.id, 100.05, meta="b")
    # Same category on another container inside its per-category feed_gap (0.3s) is dropped.
    assert state.feed("openat", c2.id, 100.2, meta="drop") is None
    # Lifecycle categories bypass both feed_gap and throttle without shifting _last_feed.
    assert state.feed("create", c1.id, 100.2, meta="img")
    assert state.feed("delete", c1.id, 100.2, meta="img")
    # Second container accepted after category feed_gap (100.4 - 100.0 >= 0.3).
    assert state.feed("openat", c2.id, 100.4, meta="c")
    # First container still inside its per-key throttle (100.7 - 100.0 < 0.8).
    assert state.feed("openat", c1.id, 100.7, meta="d") is None
    # Accepted once both per-key throttle (>= 100.8) and feed_gap (>= 100.7) elapsed.
    assert state.feed("openat", c1.id, 100.85, meta="e")
    # tcp and close use 3x feed_gap (0.9s) so high-frequency TCP does not drown syscalls.
    assert state.feed("tcp", c1.id, 100.0, meta="t1")
    assert state.feed("tcp", c2.id, 100.5, meta="t2") is None
    assert state.feed("tcp", c2.id, 100.95, meta="t3")
    assert state.feed("close", c1.id, 100.0, meta="cl1")
    assert state.feed("close", c2.id, 100.8, meta="cl2") is None
    assert state.feed("close", c2.id, 100.95, meta="cl3")


def test_i18n_edge_cases():
    with pytest.raises(SystemExit):
        I18n("does-not-exist")
    i18n = I18n("ja")
    assert i18n.dual_role("custom-role") == {
        "primary": "custom-role", "secondary": None, "lang": None,
    }
    assert i18n.dual_probe("custom-probe") == {
        "primary": "custom-probe", "secondary": None, "lang": None,
    }
    i18n.data = dict(i18n.data, title='<script>"x"</script>')
    rendered = i18n.html("title")
    assert "<script>" not in rendered
    assert "&lt;script&gt;&quot;x&quot;&lt;/script&gt;" in rendered


def test_hub_queue_overflow():
    async def run():
        hub = Hub()
        client = Client(ws=None)
        hub.add("events", client)
        for index in range(QUEUE_SIZE + 5):
            await hub.broadcast("events", {"seq": index})
        assert client.queue.qsize() == QUEUE_SIZE
        drained = [client.queue.get_nowait()["seq"] for _ in range(QUEUE_SIZE)]
        assert drained == list(range(5, QUEUE_SIZE + 5))

    asyncio.run(run())


def test_index_page(tmp_path):
    asyncio.run(_index_page(tmp_path))


async def _index_page(tmp_path):
    async with demo(tmp_path) as (backend, client, fake):
        response = await client.get("/")
        assert response.status == 200
        page = await response.text()
        assert ' <span class="i18n-secondary" lang="ja">' in page
        assert 'Create Container <span class="i18n-secondary" lang="ja">コンテナ作成</span>' in page
        assert "eBPF イベント" in page
        assert '<div class="probe is-down" id="probe">' in page
        assert '<select id="template" autocomplete="off">' in page
        assert '<option value="random" selected>Random / ランダム</option>' in page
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
        assert '<option value="random" selected>Random</option>' in page
        assert "Worker" in page and "ワーカー" not in page


def test_events_feed(tmp_path):
    asyncio.run(_events_feed(tmp_path))


async def _events_feed(tmp_path):
    async with demo(tmp_path, preseed_fixtures=True) as (backend, client, fake):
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
        # wan-sink (role == "internet") never emits lifecycle or container-scoped feed entries.
        assert not any(e["container_name"] == "wan-sink" for e in snapshot["events"])
        wan_id = by_name["wan-sink"]["id"]
        await backend.ingest("trace_exec", json.dumps({
            "args": "/bin/true", "runtime": {"containerId": wan_id},
        }))
        await backend.ingest("trace_tcp", json.dumps({
            "type": "accept",
            "src": {"addr": by_name["traffic-gen"]["ip"], "port": 40000},
            "dst": {"addr": by_name["wan-sink"]["ip"], "port": 8443},
            "runtime": {"containerId": wan_id},
        }))
        assert await recv_idle(ws) == []

        open_lines = fixture_lines("trace_open.jsonl")
        expected_open_ts = [
            json.loads(line)["timestamp_raw"] / 1e9
            for line in open_lines
            if (json.loads(line).get("fname") or "").startswith("/tmp/jobs/")
        ]
        for line in open_lines:
            await backend.ingest("trace_open", line)
        opens = await recv_until(ws, lambda ms: len(ms) >= len(expected_open_ts))
        assert len(opens) == len(expected_open_ts)
        assert all(m["type"] == "ebpf" and m["category"] == "openat" for m in opens)
        assert all(m["container_id"] == WORKER for m in opens)
        assert all(m["container_name"] == "rec-worker" for m in opens)
        assert all(m["meta"].startswith("/tmp/jobs/") for m in opens)
        assert all(m["probe_label"] == {"primary": "open()", "secondary": "open()", "lang": "ja"}
                   for m in opens)
        assert [m["ts"] for m in opens] == pytest.approx(expected_open_ts)
        assert not any("ld.so.cache" in (m.get("meta") or "") for m in opens)

        exec_lines = fixture_lines("trace_exec.jsonl")
        expected_exec_ts = [json.loads(line)["timestamp_raw"] / 1e9 for line in exec_lines]
        for line in exec_lines:
            await backend.ingest("trace_exec", line)
        execs = await recv_until(ws, lambda ms: len(ms) >= len(expected_exec_ts))
        assert len(execs) == len(expected_exec_ts)
        assert all(m["category"] == "exec" and m["container_id"] == WORKER for m in execs)
        assert all(m["probe_label"] == {"primary": "exec()", "secondary": "exec()", "lang": "ja"}
                   for m in execs)
        assert [m["ts"] for m in execs] == pytest.approx(expected_exec_ts)
        assert all("\u00a0" not in m["meta"] for m in execs)
        assert any(m["meta"] == "/usr/bin/sha256sum /tmp/jobs/img_1.dat"
                   for m in execs)
        # First exec line is a long python3 -c script and must truncate at MAX_META.
        assert execs[0]["meta"].startswith("python3 -c ")
        assert len(execs[0]["meta"]) == MAX_META

        tcp_lines = fixture_lines("trace_tcp.jsonl")
        for line in tcp_lines:
            await backend.ingest("trace_tcp", line)
        tcp = await recv_until(ws, lambda ms: len(ms) >= len(tcp_lines))
        connects = [m for m in tcp if m["category"] == "tcp" and m["container_id"] == WORKER]
        accepts = [m for m in tcp if m["category"] == "tcp" and m["container_id"] == SERVER]
        closes = [m for m in tcp if m["category"] == "close"]
        assert connects and accepts and closes
        # accept swaps src/dst so client -> server stays rec-worker -> rec-server:8080
        assert all(m["src"] == "rec-worker" and m["dst"] == "rec-server"
                   and m["port"] == 8080 for m in accepts)
        assert {m["container_id"] for m in closes} == {WORKER, SERVER}
        assert all(m["src"] == "rec-worker" and m["dst"] == "rec-server"
                   and m["port"] == 8080 for m in closes)

        # Ingest edge cases: blank, malformed JSON, non-list top_tcp, empty exec args, dropped gateway.
        await backend.ingest("trace_open", "   ")
        await backend.ingest("trace_exec", "{not-json")
        await backend.ingest("top_tcp", '{"not": "a list"}')
        await backend.ingest("trace_exec", json.dumps({
            "args": "", "runtime": {"containerId": WORKER},
        }))
        for kind in ("connect", "close"):
            await backend.ingest("trace_tcp", json.dumps({
                "type": kind,
                "src": {"addr": "10.89.0.3", "port": 40000},
                "dst": {"addr": "10.89.0.1", "port": 53},
                "runtime": {"containerId": WORKER},
            }))
        assert await recv_idle(ws) == []

        # mntns resolution fallback: seed mntns via host_root/proc/<pid>/ns/mnt stat,
        # then resolve an event with empty containerId via its mntns_id.
        pid = 4242
        ns_file = tmp_path / "host" / "proc" / str(pid) / "ns" / "mnt"
        ns_file.parent.mkdir(parents=True)
        ns_file.write_text("")
        inode = os.stat(ns_file).st_ino
        backend.state.mntns_index.clear()
        await backend.ingest("trace_exec", json.dumps({
            "args": "/bin/true",
            "runtime": {"containerId": WORKER, "containerPid": pid},
        }))
        await backend.ingest("trace_exec", json.dumps({
            "args": "/bin/echo\u00a0mntns-ok",
            "mntns_id": inode,
            "runtime": {"containerId": ""},
        }))
        # Also verify worker_mntns.txt inode fallback when cached from proc.mntns_id.
        fixture_mntns = int(fixture("worker_mntns.txt").strip())
        backend.state.mntns_index[fixture_mntns] = WORKER
        await backend.ingest("trace_open", json.dumps({
            "fname": "/tmp/jobs/mntns.dat",
            "proc": {"mntns_id": fixture_mntns},
            "runtime": {"containerId": ""},
        }))
        fallback = await recv_until(ws, lambda ms: len(ms) >= 3)
        assert [m["meta"] for m in fallback] == [
            "/bin/true", "/bin/echo mntns-ok", "/tmp/jobs/mntns.dat",
        ]
        assert all(m["container_id"] == WORKER for m in fallback)

        # History is bounded at maxlen=50 and replayed on a new WS /events connection.
        assert len(backend.state.history) == 50
        ws2 = await client.ws_connect("/events")
        snap2 = await ws2.receive_json()
        assert len(snap2["events"]) == 50
        assert snap2["events"][-1]["meta"] == "/tmp/jobs/mntns.dat"
        await ws2.close()

        response = await client.post("/container", json={"template": "worker"})
        assert response.status == 201
        created = await response.json()
        assert created["name"] == "image-worker-2"
        msgs = await recv_until(
            ws,
            lambda ms: (
                any(m["type"] == "container_create"
                    and m["container"]["id"] == created["id"] for m in ms)
                and any(m.get("category") == "create"
                        and m["container_name"] == created["name"] for m in ms)
            ),
        )
        assert msgs
        await ws.close()


def test_traffic(tmp_path):
    asyncio.run(_traffic(tmp_path))


async def _traffic(tmp_path):
    async with demo(tmp_path, preseed_fixtures=True) as (backend, client, fake):
        ws = await client.ws_connect("/traffic")
        snapshot = await ws.receive_json()
        assert snapshot == {"type": "snapshot", "links": []}

        for line in fixture_lines("trace_tcp.jsonl"):
            await backend.ingest("trace_tcp", line)
        connects = await recv_until(
            ws, lambda ms: any(m["type"] == "connect" for m in ms))
        assert connects == [{
            "type": "connect", "src": WORKER, "dst": SERVER,
            "port": 8080, "ts": connects[0]["ts"],
        }]

        top_lines = fixture_lines("top_tcp.jsonl")
        non_empty = sum(1 for line in top_lines if json.loads(line))
        for line in top_lines:
            await backend.ingest("top_tcp", line)
        packets = await recv_until(ws, lambda ms: len(ms) >= non_empty)
        assert len(packets) == non_empty
        # Mirrored client+server rows must deduplicate to 1152 (never 2304).
        assert all(m["type"] == "packet" and m["src"] == WORKER
                   and m["dst"] == SERVER and m["port"] == 8080
                   and m["bytes"] == 1152 for m in packets)
        snap = backend.traffic_snapshot()
        assert len(snap["links"]) == 1
        assert snap["links"][0]["bytes"] == 1152 * non_empty

        for line in fixture_lines("trace_tcp_egress_derived.jsonl"):
            await backend.ingest("trace_tcp", line)
        for line in fixture_lines("top_tcp_egress_derived.jsonl"):
            await backend.ingest("top_tcp", line)
        messages = await recv_until(
            ws,
            lambda ms: sum(1 for m in ms if m["type"] == "packet") >= 2,
        )
        outbound = [m for m in messages if m["type"] == "packet"
                    and m["src"] == WORKER and m["dst"] == "internet"]
        inbound = [m for m in messages if m["type"] == "packet"
                   and m["src"] == "internet" and m["dst"] == WORKER]
        assert len(outbound) == 1
        assert outbound[0]["port"] == 443 and outbound[0]["bytes"] == 1300
        assert len(inbound) == 1
        assert inbound[0]["port"] == 8443 and inbound[0]["bytes"] == 1000
        assert any(m["type"] == "connect" and m["dst"] == "internet"
                   and m["port"] == 443 for m in messages)

        # Filtered traffic: gateway, ::1 loopback, ephemeral-to-ephemeral, self-edge.
        def edges():
            return {(link["src"], link["dst"], link["port"])
                    for link in backend.state.links()}

        before = edges()
        ignored = [
            {"src": {"addr": "10.89.0.3", "port": 40000},
             "dst": {"addr": "10.89.0.1", "port": 53},
             "sent_raw": 90, "received_raw": 90},
            {"src": {"addr": "::1", "port": 40000},
             "dst": {"addr": "::1", "port": 8080},
             "sent_raw": 50, "received_raw": 50},
            {"src": {"addr": "10.89.0.3", "port": 40000},
             "dst": {"addr": "10.89.0.2", "port": 40001},
             "sent_raw": 50, "received_raw": 50},
            {"src": {"addr": "10.89.0.3", "port": 40000},
             "dst": {"addr": "10.89.0.3", "port": 8080},
             "sent_raw": 50, "received_raw": 50},
        ]
        await backend.ingest("top_tcp", json.dumps(ignored))
        assert edges() == before
        assert await recv_idle(ws) == []

        # IPv4-mapped IPv6 normalizes to existing container edge.
        await backend.ingest("top_tcp", json.dumps([{
            "src": {"addr": "::ffff:10.89.0.3", "port": 51111},
            "dst": {"addr": "::ffff:10.89.0.2", "port": 8080},
            "sent_raw": 100, "received_raw": 200,
        }]))
        mapped = await recv_until(ws, lambda ms: len(ms) >= 1)
        assert mapped[0]["src"] == WORKER and mapped[0]["dst"] == SERVER
        assert mapped[0]["bytes"] == 300

        # Deterministic TTL expiry disconnects all 3 edges and empties links().
        await backend.tick(now=time.time() + backend.state.edge_ttl + 1.0)
        disc = await recv_until(ws, lambda ms: len(ms) >= 3)
        assert {(m["src"], m["dst"], m["port"]) for m in disc} == {
            (WORKER, SERVER, 8080),
            (WORKER, "internet", 443),
            ("internet", WORKER, 8443),
        }
        assert all(m["type"] == "disconnect" for m in disc)
        assert backend.state.links() == []

        # Deleting a container disconnects its edges immediately.
        for line in fixture_lines("top_tcp.jsonl"):
            await backend.ingest("top_tcp", line)
        await recv_until(ws, lambda ms: sum(1 for m in ms if m["type"] == "packet") >= non_empty)
        response = await client.delete("/container/" + SERVER)
        assert response.status == 204
        disc = await recv_until(ws, lambda ms: any(m["type"] == "disconnect" for m in ms))
        assert disc == [{
            "type": "disconnect", "src": WORKER, "dst": SERVER,
            "port": 8080, "ts": disc[0]["ts"],
        }]

        # Deleting wan-sink via Podman sync clears "internet" edges.
        for line in fixture_lines("top_tcp_egress_derived.jsonl"):
            await backend.ingest("top_tcp", line)
        await recv_until(ws, lambda ms: sum(1 for m in ms if m["type"] == "packet") >= 2)
        wan_id = next(c.id for c in backend.state.containers.values()
                      if c.role == "internet")
        await backend.podman.delete(wan_id)
        await backend.sync_inventory()
        wan_disc = await recv_until(ws, lambda ms: len(ms) >= 2)
        assert {(m["src"], m["dst"], m["port"]) for m in wan_disc} == {
            (WORKER, "internet", 443),
            ("internet", WORKER, 8443),
        }
        assert backend.state.links() == []
        await ws.close()


def test_lifecycle(tmp_path, monkeypatch):
    asyncio.run(_lifecycle(tmp_path, monkeypatch))


async def _lifecycle(tmp_path, monkeypatch):
    # 4352 MiB yields real compute_cap == 5 on /24 (no manual state.cap mutation).
    meminfo = f"MemTotal: {4352 * 1024} kB\n"
    async with demo(tmp_path, meminfo=meminfo) as (backend, client, fake):
        assert backend.state.spawned() == 0
        assert backend.state.cap == 5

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

        # Non-demo containers on the host must be filtered out and undeletable.
        foreign_id = fake.add_running("host-other", labels={"other": "1"}, ip="10.89.0.88")
        await backend.sync_inventory()
        assert foreign_id not in backend.state.containers
        assert (await client.delete("/container/" + foreign_id)).status == 404

        # Delayed IP assignment exercises wait_for_container() polling loop.
        fake.ip_delay = 0.15
        response = await client.post("/container", json={"template": "worker"})
        assert response.status == 201
        spawned_worker = await response.json()
        assert spawned_worker["name"] == "image-worker-2"
        assert spawned_worker["ip"].startswith("10.89.0.")
        fake.ip_delay = 0.0

        response = await client.post("/container", json={"template": "load-gen"})
        assert response.status == 201
        created = await response.json()
        assert created["name"] == "traffic-gen-1"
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

        # Empty body defaults to "random".
        response = await client.post("/container")
        assert response.status == 201
        default_created = await response.json()
        assert default_created["role"] in CONCRETE_ROLES

        # Cap reached (5 spawned).
        response = await client.post("/container", json={"template": "worker"})
        assert response.status == 429

        # Concurrent POST /container racing for the last slot yields one 201 and one 429.
        assert (await client.delete("/container/" + spawned_worker["id"])).status == 204
        r1, r2 = await asyncio.gather(
            client.post("/container", json={"template": "worker"}),
            client.post("/container", json={"template": "worker"}),
        )
        assert sorted([r1.status, r2.status]) == [201, 429]

        # Validation & Podman failure paths.
        bad_json = await client.post("/container", data="{bad")
        assert bad_json.status == 400
        assert (await bad_json.json()) == {"error": "invalid json"}

        response = await client.post("/container", json={"template": "nope"})
        assert response.status == 400

        assert (await client.delete("/container/" + database["id"])).status == 204
        fake.fail_create = True
        err_resp = await client.post("/container", json={"template": "worker"})
        assert err_resp.status == 500
        fake.fail_create = False

        # Container that starts without ever getting an IP raises PodmanError -> 500.
        import backend.app as app_mod

        orig_wait = app_mod.wait_for_container
        monkeypatch.setattr(
            app_mod, "wait_for_container",
            lambda podman, name, timeout=0.15: orig_wait(podman, name, timeout=0.15),
        )
        fake.assign_ip = False
        no_ip = await client.post("/container", json={"template": "worker"})
        assert no_ip.status == 500
        assert "did not get an address" in (await no_ip.json())["error"]
        fake.assign_ip = True
        monkeypatch.setattr(app_mod, "wait_for_container", orig_wait)

        # Delete a real CORE_STACK container (postgres-db) and verify WS event + reset recovery.
        ws = await client.ws_connect("/events")
        await ws.receive_json()
        pg_id = next(c.id for c in backend.state.containers.values()
                     if c.name == "postgres-db")
        response = await client.delete("/container/" + pg_id)
        assert response.status == 204
        ident, query = fake.delete_requests[-1]
        assert ident == pg_id
        assert query == {"force": "true", "timeout": "1", "v": "true"}
        del_msgs = await recv_until(
            ws,
            lambda ms: any(m["type"] == "container_delete"
                           and m["container"]["id"] == pg_id for m in ms),
        )
        assert any(m.get("category") == "delete" and m["container_name"] == "postgres-db"
                   for m in del_msgs)
        assert pg_id not in backend.state.containers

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
        demo_running = [c for c in fake.inventory
                        if (c.get("Labels") or {}).get("com.suse.ebpf-demo") == "true"]
        assert len(demo_running) == 6
        await ws.close()


def test_startup_image_checks(tmp_path):
    async def run():
        missing_one = set(CORE_IMAGES) - {CORE_IMAGES[0]}
        async with demo(tmp_path / "missing", images=missing_one, start=False) as (backend, _, _):
            with pytest.raises(RuntimeError, match="missing demo images"):
                await backend.start()

        async with demo(tmp_path / "err", start=False) as (backend, _, fake):
            fake.image_status[CORE_IMAGES[0]] = 500
            with pytest.raises(PodmanError, match="500"):
                await backend.start()

    asyncio.run(run())


def test_podman_events_stream(tmp_path):
    async def run():
        async with demo(tmp_path) as (backend, client, fake):
            ws = await client.ws_connect("/events")
            await ws.receive_json()

            watcher = asyncio.create_task(backend.watch_podman_events())
            # Wait until watch_podman_events has subscribed to FakePodman.
            for _ in range(50):
                if fake._queues:
                    break
                await asyncio.sleep(0.01)
            assert fake._queues

            # Replay recorded podman_events.jsonl (contains create, init, start, died, remove)
            # plus blank and malformed lines.
            lists_before = len(fake.list_requests)
            events = fixture_lines("podman_events.jsonl")
            create_only = [line for line in events
                           if json.loads(line)["status"] in ("create", "init")]
            for line in create_only:
                await fake.emit_raw(line)
            await fake.emit_raw("")
            await fake.emit_raw("{malformed")
            await asyncio.sleep(0.05)
            # create/init/blank/malformed must not trigger sync_inventory.
            assert len(fake.list_requests) == lists_before

            # Adding a container + emitting start syncs inventory and broadcasts container_create.
            new_id = fake.add_running("event-worker", role="worker", ip="10.89.0.77")
            await fake.emit("start", new_id)
            created_msgs = await recv_until(
                ws,
                lambda ms: any(m["type"] == "container_create"
                               and m["container"]["id"] == new_id for m in ms),
            )
            assert created_msgs

            # Removing it + emitting remove broadcasts container_delete.
            fake._running.discard(new_id)
            fake.inventory = [c for c in fake.inventory if c["Id"] != new_id]
            await fake.emit("remove", new_id)
            deleted_msgs = await recv_until(
                ws,
                lambda ms: any(m["type"] == "container_delete"
                               and m["container"]["id"] == new_id for m in ms),
            )
            assert deleted_msgs

            # Closing the Podman event stream raises PodmanError (crash-only recovery).
            await fake.close_events()
            with pytest.raises(PodmanError, match="event stream ended"):
                await watcher
            await ws.close()

    asyncio.run(run())


def test_ig_tracer_supervision(tmp_path, monkeypatch, capsys):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    args_log = tmp_path / "ig_args.jsonl"
    fake_ig = bin_dir / "ig"
    fake_ig.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys, time\n"
        f"LOG = {str(args_log)!r}\n"
        "if sys.argv[1:] == ['version']:\n"
        "    print(os.environ.get('FAKE_IG_VERSION', 'ig version v0.58.0'))\n"
        "    sys.exit(0)\n"
        "with open(LOG, 'a') as f:\n"
        "    f.write(json.dumps(sys.argv[1:]) + '\\n')\n"
        "gadget = sys.argv[2]\n"
        "print('stderr-notice:' + gadget, file=sys.stderr, flush=True)\n"
        "if 'top_tcp' in gadget:\n"
        "    # >64 KiB line verifies raised asyncio StreamReader LINE_LIMIT.\n"
        "    big = json.dumps([{'pad': 'x' * 70000}])\n"
        "    print(big, flush=True)\n"
        "    time.sleep(0.05)\n"
        "    sys.exit(7)\n"
        "time.sleep(5)\n"
    )
    fake_ig.chmod(fake_ig.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ.get('PATH', '')}")

    async def run():
        assert await gadget_tag() == "v0.58.0"

        monkeypatch.setenv("FAKE_IG_VERSION", "unknown")
        with pytest.raises(RuntimeError, match="ig version"):
            await gadget_tag()
        monkeypatch.delenv("FAKE_IG_VERSION")

        ingested = []

        async def ingest(gadget, line):
            ingested.append((gadget, len(line)))

        tracer = IgTracer(Settings(podman_socket="/tmp/fake.sock"), ingest)
        with pytest.raises(RuntimeError, match="ig top_tcp exited with 7"):
            await tracer.run()

        recorded = [json.loads(line) for line in args_log.read_text().splitlines()]
        by_gadget = {argv[1].split("/")[-1].split(":")[0]: argv for argv in recorded}
        assert set(by_gadget) == {"trace_tcp", "top_tcp", "trace_open", "trace_exec"}
        assert "--map-fetch-interval" in by_gadget["top_tcp"]
        assert "1000ms" in by_gadget["top_tcp"]
        assert "--filter" in by_gadget["trace_open"]
        assert "fname~^/tmp/jobs/" in by_gadget["trace_open"]
        assert any(gadget == "top_tcp" and size > 70000 for gadget, size in ingested)

    asyncio.run(run())
    captured = capsys.readouterr()
    assert "ig[top_tcp] stderr-notice:" in captured.err
