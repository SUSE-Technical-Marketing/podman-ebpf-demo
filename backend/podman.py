"""Minimal Podman REST client over the rootful Unix socket."""
import asyncio
import json
from urllib.parse import quote

import aiohttp

from .config import ContainerSpec, LABEL_DEMO, LABEL_ROLE
from .state import Container

# aiohttp needs an absolute URL even when the connector is a Unix socket; the
# authority is never resolved, the socket path decides the peer.
BASE = "http://d"


class PodmanError(RuntimeError):
    pass


class Podman:
    def __init__(self, settings):
        self.settings = settings
        self.session: aiohttp.ClientSession | None = None

    async def open(self):
        self.session = aiohttp.ClientSession(
            connector=aiohttp.UnixConnector(path=self.settings.podman_socket),
            timeout=aiohttp.ClientTimeout(total=30),
            read_bufsize=1 << 20,
        )

    async def close(self):
        if self.session:
            await self.session.close()

    # --- reads -------------------------------------------------------------

    async def network(self) -> dict:
        async with self.session.get(
                f"{BASE}/v4.0.0/libpod/networks/{self.settings.network}/json") as resp:
            if resp.status != 200:
                raise PodmanError(
                    f"network {self.settings.network} unavailable "
                    f"({resp.status}): {await resp.text()}")
            return await resp.json()

    async def image_exists(self, image: str) -> bool:
        async with self.session.get(
                f"{BASE}/v4.0.0/libpod/images/{quote(image, safe='')}/exists") as resp:
            if resp.status == 404:
                return False
            if resp.status >= 400:
                raise PodmanError(f"image check for {image} failed ({resp.status})")
            return True

    async def containers(self) -> list[Container]:
        filters = json.dumps({"label": [f"{LABEL_DEMO}=true"]})
        async with self.session.get(f"{BASE}/containers/json",
                                    params={"filters": filters}) as resp:
            if resp.status != 200:
                raise PodmanError(f"container list failed ({resp.status})")
            raw = await resp.json()
        result = []
        for item in raw:
            labels = item.get("Labels") or {}
            networks = (item.get("NetworkSettings") or {}).get("Networks") or {}
            endpoint = networks.get(self.settings.network) or {}
            name = (item.get("Names") or ["/?"])[0].lstrip("/")
            result.append(Container(
                id=item["Id"],
                name=name,
                image=item.get("Image", ""),
                role=labels.get(LABEL_ROLE, "unknown"),
                ip=endpoint.get("IPAddress", ""),
            ))
        return result

    async def events(self):
        filters = json.dumps({"label": [f"{LABEL_DEMO}=true"]})
        timeout = aiohttp.ClientTimeout(total=None, sock_read=None)
        async with self.session.get(f"{BASE}/v4.0.0/libpod/events",
                                    params={"filters": filters},
                                    timeout=timeout) as resp:
            if resp.status != 200:
                raise PodmanError(f"event stream failed ({resp.status})")
            while True:
                line = await resp.content.readline()
                if not line:
                    raise PodmanError("Podman event stream ended")
                line = line.strip()
                if not line:
                    continue
                try:
                    yield json.loads(line)
                except ValueError:
                    continue

    # --- mutations ---------------------------------------------------------

    async def create(self, spec: ContainerSpec,
                     name: str | None = None) -> str:
        container_name = name or spec.name
        payload = {
            "name": container_name,
            "image": spec.image,
            "labels": {LABEL_DEMO: "true", LABEL_ROLE: spec.role},
            "networks": {self.settings.network: {}},
            "resource_limits": {
                "memory": {"limit": spec.memory_mb * 1024 * 1024},
            },
        }
        if spec.command:
            payload["command"] = list(spec.command)
        if spec.env:
            payload["env"] = dict(var.split("=", 1) for var in spec.env)
        if spec.tmpfs:
            payload["mounts"] = [{
                "type": "tmpfs",
                "source": "tmpfs",
                "destination": spec.tmpfs,
                "options": ["rw", "nosuid", "nodev", "size=128m"],
            }]
        async with self.session.post(f"{BASE}/v4.0.0/libpod/containers/create",
                                     json=payload) as resp:
            body = await resp.text()
            if resp.status not in (200, 201):
                raise PodmanError(
                    f"create {container_name} failed ({resp.status}): {body}")
            data = json.loads(body)
        return data["Id"]

    async def start(self, container_id: str):
        async with self.session.post(
                f"{BASE}/v4.0.0/libpod/containers/{container_id}/start") as resp:
            if resp.status not in (200, 204, 304):
                raise PodmanError(
                    f"start {container_id[:12]} failed ({resp.status}): "
                    f"{await resp.text()}")

    async def delete(self, container_id: str):
        async with self.session.delete(
                f"{BASE}/v4.0.0/libpod/containers/{container_id}",
                params={"force": "true", "timeout": "1", "v": "true"}) as resp:
            if resp.status not in (200, 204, 404):
                raise PodmanError(
                    f"delete {container_id[:12]} failed ({resp.status}): "
                    f"{await resp.text()}")


async def wait_for_container(podman: Podman, prefix: str, timeout: float = 5.0):
    """Podman assigns the address on start, so the inventory lags a moment."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        for container in await podman.containers():
            if container.name == prefix and container.ip:
                return container
        await asyncio.sleep(0.1)
    return None
