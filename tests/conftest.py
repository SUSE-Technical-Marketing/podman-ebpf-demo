"""Fake Podman socket + the real backend, fed from recorded fixtures."""
import asyncio
import contextlib
import json
import pathlib
import uuid

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from backend.app import Backend, create_app
from backend.config import Settings

FIXTURES = pathlib.Path(__file__).parent / "fixtures"
REPO = pathlib.Path(__file__).parent.parent
NET = "ebpf-demo"


def fixture_lines(name):
    return [line for line in (FIXTURES / name).read_text().splitlines() if line]


def fixture(name):
    return (FIXTURES / name).read_text()


class FakePodman:
    """Just enough of the libpod API to exercise the real client paths."""

    def __init__(self):
        self.network = json.loads(fixture("podman_network.json"))
        self.network["name"] = NET
        self.inventory = json.loads(fixture("podman_containers_compat.json"))
        for container in self.inventory:
            networks = container["NetworkSettings"]["Networks"]
            networks[NET] = networks.pop("ebpf-demo-rec")
        self.create_requests = []
        self.delete_requests = []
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
        for queue in list(self._queues):
            await queue.put(None)
        await self.runner.cleanup()

    async def handle_network(self, request):
        if request.match_info["name"] != NET:
            return web.json_response({"message": "no such network"}, status=404)
        return web.json_response(self.network)

    async def handle_image(self, request):
        return web.Response(status=204)

    async def handle_list(self, request):
        return web.json_response(self.inventory)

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
                await response.write((json.dumps(event) + "\n").encode())
        finally:
            self._queues.discard(queue)
        return response

    async def emit(self, status, container_id):
        for queue in list(self._queues):
            await queue.put({"status": status, "id": container_id,
                             "Type": "container"})

    def find(self, ident):
        for container in self.inventory:
            if container["Id"] == ident or container["Names"] == ["/" + ident]:
                return container
        return None

    async def handle_create(self, request):
        spec = await request.json()
        self.create_requests.append(spec)
        container_id = uuid.uuid4().hex + uuid.uuid4().hex
        ip = "10.89.0.%d" % self._next_ip
        self._next_ip += 1
        self.inventory.append({
            "Id": container_id,
            "Names": ["/" + spec["name"]],
            "Image": spec["image"],
            "Labels": spec.get("labels", {}),
            "NetworkSettings": {"Networks": {NET: {"IPAddress": ip}}},
        })
        return web.json_response({"Id": container_id, "Warnings": []},
                                 status=201)

    async def handle_start(self, request):
        container = self.find(request.match_info["cid"])
        if container is None:
            return web.json_response({"message": "no such container"},
                                     status=404)
        await self.emit("start", container["Id"])
        return web.Response(status=204)

    async def handle_delete(self, request):
        ident = request.match_info["cid"]
        container = self.find(ident)
        if container is None:
            return web.json_response({"message": "no such container"},
                                     status=404)
        self.delete_requests.append((ident, dict(request.query)))
        self.inventory.remove(container)
        await self.emit("remove", container["Id"])
        return web.Response(status=204)

    def add(self, name, role, image="localhost/ebpf-demo-app:latest",
            ip="10.89.0.99"):
        container_id = uuid.uuid4().hex + uuid.uuid4().hex
        self.inventory.append({
            "Id": container_id,
            "Names": ["/" + name],
            "Image": image,
            "Labels": {"com.suse.ebpf-demo": "true",
                       "com.suse.ebpf-demo.role": role},
            "NetworkSettings": {"Networks": {NET: {"IPAddress": ip}}},
        })
        return container_id


@contextlib.asynccontextmanager
async def demo(tmp_path, lang="ja", meminfo=None, throttle=0.0, edge_ttl=0.05):
    proc = tmp_path / "host" / "proc"
    proc.mkdir(parents=True)
    (proc / "meminfo").write_text(meminfo or fixture("proc_meminfo.txt"))
    socket_path = tmp_path / "podman.sock"
    fake = FakePodman()
    await fake.start(socket_path)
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
        await backend.start()
        client = TestClient(TestServer(create_app(backend)))
        await client.start_server()
        yield backend, client, fake
    finally:
        if client is not None:
            await client.close()
        await backend.podman.close()
        await fake.stop()


async def drain(ws, seconds=0.25):
    loop = asyncio.get_running_loop()
    deadline = loop.time() + seconds
    messages = []
    while True:
        remaining = deadline - loop.time()
        if remaining <= 0:
            return messages
        try:
            messages.append(await ws.receive_json(timeout=remaining))
        except asyncio.TimeoutError:
            return messages
