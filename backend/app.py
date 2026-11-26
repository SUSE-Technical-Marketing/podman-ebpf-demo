"""aiohttp server: SSR page, WebSocket hubs, Podman lifecycle, ig ingestion."""
import argparse
import asyncio
import ipaddress
import json
import random
import sys
import time

from aiohttp import WSMsgType, web

from .capture import CaptureError, CaptureManager, resolve_target
from .config import (CORE_IMAGES, CORE_STACK, DEFAULT_MAX_CONTAINERS,
                     SPAWN_TEMPLATES, Settings)
from .i18n import I18n
from .ig_tracer import IgTracer
from .podman import Podman, PodmanError, wait_for_container
from .state import State

MAX_META = 200
QUEUE_SIZE = 200


class CapReached(Exception):
    """POST /container hit the configured container limit."""


class Hub:
    """One bounded queue per WebSocket; old telemetry is dropped when full."""

    def __init__(self):
        self.channels: dict[str, set[asyncio.Queue]] = {
            "events": set(), "traffic": set(),
        }

    def add(self, channel, queue: asyncio.Queue):
        self.channels[channel].add(queue)

    def discard(self, channel, queue: asyncio.Queue):
        self.channels[channel].discard(queue)

    def broadcast(self, channel, message):
        for queue in list(self.channels[channel]):
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            queue.put_nowait(message)


class Backend:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.i18n = I18n(settings.lang)
        self.state = State(self.i18n, cap=0,
                           edge_ttl=settings.edge_ttl,
                           throttle=settings.throttle,
                           feed_gap=settings.feed_gap)
        self.podman = Podman(settings)
        self.hub = Hub()
        self.tracer = IgTracer(settings, self.ingest)
        self.capture = CaptureManager(settings, self.state)
        self.lock = asyncio.Lock()
        self._sync_lock = asyncio.Lock()
        self.template = (settings.frontend_dir / "index.html").read_text()

    def render(self) -> str:
        return self.i18n.render(self.template, ["random", *SPAWN_TEMPLATES])

    # --- lifecycle ---------------------------------------------------------

    async def prepare(self):
        await self.podman.open()
        network = await self.podman.network()
        subnet = ipaddress.ip_network(network["subnets"][0]["subnet"])
        self.state.set_subnet(subnet)
        usable_ips = max(0, subnet.num_addresses - 3)  # network, broadcast, gateway
        self.state.cap = max(0, min(self.settings.max_containers, usable_ips))
        missing = [image for image in CORE_IMAGES
                   if not await self.podman.image_exists(image)]
        if missing:
            raise RuntimeError(
                "missing demo images, load the offline archive first: "
                + ", ".join(missing))
        await self.sync_inventory()

    async def seed(self):
        async with self.lock:
            await self._seed_locked()

    async def sync_inventory(self):
        async with self._sync_lock:
            containers = await self.podman.containers()
            created, deleted, disconnects = self.state.sync(containers)
            for container in created:
                self.hub.broadcast("events", {
                    "type": "container_create",
                    "container": self.state.container_payload(container),
                })
                if container.role != "internet":
                    entry = self.state.feed("create", container.id, time.time(),
                                            meta=container.image)
                    if entry:
                        self.hub.broadcast("events", entry)
            for container in deleted:
                if container.role != "internet":
                    entry = self.state.feed("delete", container.id, time.time(),
                                            name=container.name,
                                            meta=container.image)
                    if entry:
                        self.hub.broadcast("events", entry)
                self.hub.broadcast("events", {
                    "type": "container_delete",
                    "container": self.state.container_payload(container),
                })
            for message in disconnects:
                self.hub.broadcast("traffic", message)
            if deleted:
                await self.capture.stop_for_containers({c.id for c in deleted})

    async def watch_podman_events(self):
        async for event in self.podman.events():
            if event.get("status") in ("start", "died", "remove"):
                await self.sync_inventory()

    async def tick(self, now: float | None = None):
        for message in self.state.tick(time.time() if now is None else now):
            self.hub.broadcast("traffic", message)

    async def ticker(self):
        while True:
            await asyncio.sleep(1)
            await self.tick()

    # --- mutations ---------------------------------------------------------

    async def _launch(self, spec, name: str):
        created = await self.podman.create(spec, name)
        await self.podman.start(created)
        container = await wait_for_container(self.podman, name)
        await self.sync_inventory()
        return container

    async def _seed_one(self, core):
        await self.podman.delete(core.name)
        await self._launch(core, core.name)

    async def _seed_locked(self):
        present = {c.name for c in self.state.containers.values()}
        missing = [core for core in CORE_STACK if core.name not in present]
        if missing:
            await asyncio.gather(*(self._seed_one(core) for core in missing))
        await self.sync_inventory()

    def _next_name(self, base: str) -> str:
        used = {c.name for c in self.state.containers.values()}
        index = 1
        while f"{base}-{index}" in used:
            index += 1
        return f"{base}-{index}"

    async def spawn(self, template: str):
        if template == "random":
            template = random.choice(tuple(SPAWN_TEMPLATES))
        if template not in SPAWN_TEMPLATES:
            raise ValueError(f"unknown template {template!r}")
        async with self.lock:
            if len(self.state.containers) >= self.state.cap:
                raise CapReached("container cap reached")
            spec = SPAWN_TEMPLATES[template]
            name = self._next_name(spec.name)
            container = await self._launch(spec, name)
            if container is None:
                raise PodmanError(f"{name} did not get an address")
            return container

    async def destroy(self, container_id: str) -> bool:
        async with self.lock:
            container = self.state.containers.get(container_id)
            if container is None or container.role == "internet":
                return False
            await self.podman.delete(container.id)
            await self.sync_inventory()
            return True

    async def reset(self):
        async with self.lock:
            running = await self.podman.containers()
            ids = {c.id for c in self.state.containers.values()} | {c.id for c in running}
            if ids:
                await asyncio.gather(*(self.podman.delete(cid) for cid in ids))
            await self.sync_inventory()
            await self._seed_locked()

    # --- telemetry ---------------------------------------------------------

    async def ingest(self, gadget: str, line: str):
        line = line.strip()
        if not line:
            return
        if gadget == "trace_open" and "/tmp/jobs/" not in line:
            return
        try:
            payload = json.loads(line)
        except ValueError:
            return
        if gadget == "top_tcp":
            rows = payload if isinstance(payload, list) else []
            for message in self.state.observe_top_tcp(rows, time.time()):
                self.hub.broadcast("traffic", message)
            return

        if gadget == "trace_tcp":
            feed, messages = self.state.observe_tcp(
                payload, _ts(payload), now=time.time())
            if feed:
                self.hub.broadcast("events", feed)
            for message in messages:
                self.hub.broadcast("traffic", message)
            return

        if gadget == "trace_open":
            container_id = self.state.resolve(payload)
            fname = payload.get("fname") or ""
            if container_id and fname.startswith("/tmp/jobs/"):
                self._feed("openat", container_id, _ts(payload), fname)
            return

        if gadget == "trace_exec":
            container_id = self.state.resolve(payload)
            args = (payload.get("args") or "").replace("\u00a0", " ")
            if container_id and args:
                self._feed("exec", container_id, _ts(payload), args[:MAX_META])
            return

    def _feed(self, category, container_id, ts, meta):
        payload = self.state.feed(category, container_id, ts, meta=meta)
        if payload:
            self.hub.broadcast("events", payload)

    def events_snapshot(self) -> dict:
        return {"type": "snapshot",
                "containers": self.state.snapshot_containers(),
                "events": list(self.state.history)}

    def traffic_snapshot(self) -> dict:
        return {"type": "snapshot", "links": self.state.links()}


BACKEND = web.AppKey("backend", Backend)


def _ts(event: dict) -> float:
    raw = event.get("timestamp_raw")
    return raw / 1e9 if raw else time.time()


# --- HTTP handlers ----------------------------------------------------------

async def index(request):
    return web.Response(text=request.app[BACKEND].render(),
                        content_type="text/html")


async def _ws(request, channel, snapshot):
    backend = request.app[BACKEND]
    ws = web.WebSocketResponse(heartbeat=15.0)
    await ws.prepare(request)
    queue: asyncio.Queue = asyncio.Queue(maxsize=QUEUE_SIZE)
    backend.hub.add(channel, queue)
    await ws.send_json(snapshot(backend))
    sender = asyncio.create_task(_send_loop(ws, queue))
    try:
        async for message in ws:
            if message.type in (WSMsgType.ERROR, WSMsgType.CLOSE):
                break
    finally:
        sender.cancel()
        backend.hub.discard(channel, queue)
    return ws


async def _send_loop(ws, queue: asyncio.Queue):
    while True:
        message = await queue.get()
        try:
            await ws.send_json(message)
        except (ConnectionResetError, RuntimeError):
            return


async def ws_events(request):
    return await _ws(request, "events", lambda b: b.events_snapshot())


async def ws_traffic(request):
    return await _ws(request, "traffic", lambda b: b.traffic_snapshot())


async def ws_capture(request):
    backend = request.app[BACKEND]
    try:
        target = resolve_target(
            backend.state,
            request.query.get("src", ""),
            request.query.get("dst", ""),
            request.query.get("port", ""),
        )
    except CaptureError as exc:
        return web.json_response({"error": str(exc)}, status=exc.status)

    ws = web.WebSocketResponse(heartbeat=15.0)
    await ws.prepare(request)
    try:
        session = await backend.capture.start(target)
    except Exception as exc:  # noqa: BLE001 - capture failures must be non-fatal
        await ws.send_json({"type": "error", "error": str(exc)})
        await ws.close()
        return ws

    await ws.send_json({
        "type": "started",
        "src_name": target.src_name,
        "dst_name": target.dst_name,
        "port": target.port,
    })

    async def pump():
        while True:
            item = await session.queue.get()
            if item is None:
                await ws.close()
                return
            try:
                await ws.send_json(item)
            except (ConnectionResetError, RuntimeError):
                return

    sender = asyncio.create_task(pump())
    try:
        async for message in ws:
            if message.type in (WSMsgType.ERROR, WSMsgType.CLOSE):
                break
    finally:
        sender.cancel()
        await backend.capture.stop(session)
    return ws


async def create_container(request):
    backend = request.app[BACKEND]
    template = "random"
    raw = await request.text()
    if raw.strip():
        try:
            body = json.loads(raw)
        except ValueError:
            return web.json_response({"error": "invalid json"}, status=400)
        template = (body or {}).get("template", template)
    try:
        container = await backend.spawn(template)
    except ValueError as exc:
        return web.json_response({"error": str(exc)}, status=400)
    except CapReached as exc:
        return web.json_response({"error": str(exc)}, status=429)
    except PodmanError as exc:
        return web.json_response({"error": str(exc)}, status=500)
    return web.json_response({
        "id": container.id, "name": container.name, "ip": container.ip,
        "image": container.image, "role": container.role,
    }, status=201)


async def delete_container(request):
    backend = request.app[BACKEND]
    if not await backend.destroy(request.match_info["cid"]):
        return web.json_response({"error": "not found"}, status=404)
    return web.Response(status=204)


async def reset_demo(request):
    await request.app[BACKEND].reset()
    return web.json_response({"ok": True})


def create_app(backend: Backend) -> web.Application:
    app = web.Application()
    app[BACKEND] = backend
    app.router.add_get("/", index)
    app.router.add_get("/events", ws_events)
    app.router.add_get("/traffic", ws_traffic)
    app.router.add_get("/capture", ws_capture)
    app.router.add_post("/container", create_container)
    app.router.add_delete("/container/{cid}", delete_container)
    app.router.add_post("/reset", reset_demo)
    app.router.add_static("/static", backend.settings.frontend_dir)
    return app


async def _seed_and_trace(backend: Backend):
    await backend.seed()
    if backend.settings.ig_enabled:
        await backend.tracer.run()
    else:
        await asyncio.Event().wait()


async def serve(settings: Settings) -> int:
    backend = Backend(settings)
    await backend.prepare()
    runner = web.AppRunner(create_app(backend), access_log=None)
    await runner.setup()
    await web.TCPSite(runner, settings.bind, settings.port).start()
    tasks = [asyncio.create_task(_seed_and_trace(backend)),
             asyncio.create_task(backend.watch_podman_events()),
             asyncio.create_task(backend.ticker())]
    try:
        done, _ = await asyncio.wait(tasks,
                                     return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            if task.exception():
                print(f"fatal: {task.exception()}", file=sys.stderr, flush=True)
    finally:
        for task in tasks:
            task.cancel()
        await backend.capture.stop()
        await runner.cleanup()
        await backend.podman.close()
    return 1  # crash-only: Podman restarts the visualizer container


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Podman & eBPF demo visualizer")
    parser.add_argument("--lang", default="ja",
                        help="secondary UI language (default: ja, 'none' to disable)")
    parser.add_argument("--max-containers", type=int, default=DEFAULT_MAX_CONTAINERS,
                        help=f"maximum total demo containers (default: {DEFAULT_MAX_CONTAINERS})")
    args = parser.parse_args(argv)
    return Settings(lang=args.lang, max_containers=args.max_containers)


if __name__ == "__main__":
    sys.exit(asyncio.run(serve(parse_args())))
