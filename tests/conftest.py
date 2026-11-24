"""Fake Podman socket + the real backend, fed from recorded fixtures."""
import asyncio
import contextlib
import json
import pathlib
import tempfile
import uuid

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from backend.app import Backend, create_app
from backend.config import CORE_IMAGES, LABEL_DEMO, LABEL_ROLE, Settings

FIXTURES = pathlib.Path(__file__).parent / "fixtures"
REPO = pathlib.Path(__file__).parent.parent
NET = "ebpf-demo"


def fixture_lines(name):
    return [line for line in (FIXTURES / name).read_text().splitlines() if line]


def fixture(name):
    return (FIXTURES / name).read_text()


def _matches_labels(labels: dict, required: list[str]) -> bool:
    for expr in required:
        if "=" in expr:
            key, val = expr.split("=", 1)
            if labels.get(key) != val:
                return False
        elif expr not in labels:
            return False
    return True


class FakePodman:
    """Just enough of the libpod API to exercise the real client paths."""

    def __init__(self, *, preseed_fixtures=False, images=None):
        self.network = json.loads(fixture("podman_network.json"))
        self.network["name"] = NET
        self.images = set(CORE_IMAGES) if images is None else set(images)
        self.image_status: dict[str, int] = {}
        self.inventory = []
        self._running: set[str] = set()
        if preseed_fixtures:
            for container in json.loads(fixture("podman_containers_compat.json")):
                networks = container["NetworkSettings"]["Networks"]
                networks[NET] = networks.pop("ebpf-demo-rec")
                self.inventory.append(container)
                self._running.add(container["Id"])
        self.create_requests = []
        self.delete_requests = []
        self.list_requests = []
        self.ip_delay = 0.0
        self.assign_ip = True
        self.fail_create = False
        self._queues = set()
        self._next_ip = 10

    async def start(self, socket_path):
        app = web.Application()
        app.router.add_get("/v4.0.0/libpod/networks/{name}/json",
                           self.handle_network)
        app.router.add_get("/v4.0.0/libpod/images/{image:.*}/exists",
                           self.handle_image)
        app.router.add_get("/containers/json", self.handle_list)
        app.router.add_get("/v4.0.0/libpod/events", self.handle_events)
        app.router.add_post("/v4.0.0/libpod/containers/create",
                            self.handle_create)
        app.router.add_post("/v4.0.0/libpod/containers/{cid}/start",
                            self.handle_start)
        app.router.add_delete("/v4.0.0/libpod/containers/{cid}",
                              self.handle_delete)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        self.site = web.UnixSite(self.runner, str(socket_path))
        await self.site.start()

    async def stop(self):
        await self.close_events()
        if hasattr(self, "runner"):
            await self.runner.cleanup()

    async def handle_network(self, request):
        if request.match_info["name"] != NET:
            return web.json_response({"message": "no such network"}, status=404)
        return web.json_response(self.network)

    async def handle_image(self, request):
        image = request.match_info["image"]
        if image in self.image_status:
            return web.Response(status=self.image_status[image])
        if image not in self.images:
            return web.Response(status=404)
        return web.Response(status=204)

    async def handle_list(self, request):
        raw = request.query.get("filters")
        filters = json.loads(raw) if raw else {}
        labels = filters.get("label") or []
        self.list_requests.append(filters)
        result = [
            c for c in self.inventory
            if c["Id"] in self._running
            and _matches_labels(c.get("Labels") or {}, labels)
        ]
        return web.json_response(result)

    async def handle_events(self, request):
        response = web.StreamResponse(
            headers={"Content-Type": "application/json"})
        await response.prepare(request)
        queue = asyncio.Queue()
        self._queues.add(queue)
        try:
            while True:
                event = await queue.get()
                if event is None:
                    break
                line = event if isinstance(event, str) else json.dumps(event)
                await response.write((line + "\n").encode())
        finally:
            self._queues.discard(queue)
        return response

    async def emit(self, status, container_id):
        for queue in list(self._queues):
            await queue.put({"status": status, "id": container_id,
                             "Type": "container"})

    async def emit_raw(self, line: str):
        for queue in list(self._queues):
            await queue.put(line)

    async def close_events(self):
        for queue in list(self._queues):
            await queue.put(None)

    def find(self, ident):
        for container in self.inventory:
            if container["Id"] == ident or container["Names"] == ["/" + ident]:
                return container
        return None

    async def handle_create(self, request):
        if self.fail_create:
            return web.json_response({"message": "create failed"}, status=500)
        spec = await request.json()
        self.create_requests.append(spec)
        container_id = uuid.uuid4().hex + uuid.uuid4().hex
        self.inventory.append({
            "Id": container_id,
            "Names": ["/" + spec["name"]],
            "Image": spec["image"],
            "Labels": spec.get("labels", {}),
            "NetworkSettings": {"Networks": {NET: {"IPAddress": ""}}},
        })
        return web.json_response({"Id": container_id, "Warnings": []},
                                 status=201)

    async def handle_start(self, request):
        container = self.find(request.match_info["cid"])
        if container is None:
            return web.json_response({"message": "no such container"},
                                     status=404)
        self._running.add(container["Id"])
        if self.assign_ip:
            ip = "10.89.0.%d" % self._next_ip
            self._next_ip += 1
            if self.ip_delay > 0:
                loop = asyncio.get_running_loop()
                loop.call_later(
                    self.ip_delay,
                    container["NetworkSettings"]["Networks"][NET].__setitem__,
                    "IPAddress", ip,
                )
            else:
                container["NetworkSettings"]["Networks"][NET]["IPAddress"] = ip
        await self.emit("start", container["Id"])
        return web.Response(status=204)

    async def handle_delete(self, request):
        ident = request.match_info["cid"]
        container = self.find(ident)
        if container is None:
            return web.json_response({"message": "no such container"},
                                     status=404)
        self.delete_requests.append((ident, dict(request.query)))
        self._running.discard(container["Id"])
        self.inventory.remove(container)
        await self.emit("remove", container["Id"])
        return web.Response(status=204)

    def add_running(self, name, role=None,
                    image="localhost/ebpf-demo-app:latest",
                    ip="10.89.0.99", labels=None, cid=None):
        container_id = cid or (uuid.uuid4().hex + uuid.uuid4().hex)
        if labels is None:
            labels = {LABEL_DEMO: "true", LABEL_ROLE: role or "worker"}
        self.inventory.append({
            "Id": container_id,
            "Names": ["/" + name],
            "Image": image,
            "Labels": labels,
            "NetworkSettings": {"Networks": {NET: {"IPAddress": ip}}},
        })
        self._running.add(container_id)
        return container_id


@contextlib.asynccontextmanager
async def demo(tmp_path, lang="ja", meminfo=None, throttle=0.0, edge_ttl=5.0,
               preseed_fixtures=False, images=None, start=True):
    proc = tmp_path / "host" / "proc"
    proc.mkdir(parents=True, exist_ok=True)
    (proc / "meminfo").write_text(meminfo or fixture("proc_meminfo.txt"))
    # Keep Unix socket paths short to stay under Linux's 108-byte sun_path limit.
    sock_dir = tempfile.TemporaryDirectory(prefix="ebpf-")
    socket_path = pathlib.Path(sock_dir.name) / "p.sock"
    fake = FakePodman(preseed_fixtures=preseed_fixtures, images=images)
    settings = Settings(
        lang=lang,
        podman_socket=str(socket_path),
        host_root=str(tmp_path / "host"),
        frontend_dir=REPO / "frontend",
        throttle=throttle,
        feed_gap=0.0,
        edge_ttl=edge_ttl,
        ig_enabled=False,
    )
    backend = Backend(settings)
    client = None
    try:
        await fake.start(socket_path)
        if start:
            await backend.start()
            client = TestClient(TestServer(create_app(backend)))
            await client.start_server()
        yield backend, client, fake
    finally:
        if client is not None:
            await client.close()
        await backend.podman.close()
        await fake.stop()
        sock_dir.cleanup()


async def recv_until(ws, predicate, timeout=2.0):
    """Collect JSON messages until predicate(messages) holds."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    messages = []
    while not predicate(messages):
        remaining = deadline - loop.time()
        if remaining <= 0:
            raise AssertionError(
                f"timed out after {timeout}s waiting for WS condition; "
                f"got {len(messages)} messages: {messages[-5:]!r}"
            )
        try:
            messages.append(await ws.receive_json(timeout=remaining))
        except asyncio.TimeoutError:
            raise AssertionError(
                f"timed out after {timeout}s waiting for WS condition; "
                f"got {len(messages)} messages: {messages[-5:]!r}"
            ) from None
    return messages


async def recv_idle(ws, quiet=0.05, timeout=2.0):
    """Collect messages until the socket stays quiet for quiet seconds."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    messages = []
    while True:
        remaining = deadline - loop.time()
        if remaining <= 0:
            return messages
        try:
            messages.append(await ws.receive_json(timeout=min(quiet, remaining)))
        except asyncio.TimeoutError:
            return messages
