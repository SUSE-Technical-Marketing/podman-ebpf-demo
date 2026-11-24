"""Container inventory, IP classification and the TCP edge model."""
import ipaddress
import os
import time
from collections import deque
from dataclasses import dataclass

SERVER_PORT_LIMIT = 32768
INTERNET = "internet"


@dataclass(frozen=True)
class Container:
    id: str
    name: str
    image: str
    role: str
    ip: str


@dataclass
class Edge:
    src: str
    dst: str
    port: int
    bytes: int = 0
    last_seen: float = 0.0


class State:
    def __init__(self, i18n, cap, edge_ttl, throttle, feed_gap=0.0,
                 host_root="/", history=50):
        self.i18n = i18n
        self.cap = cap
        self.edge_ttl = edge_ttl
        self.throttle = throttle
        self.feed_gap = feed_gap
        self.host_root = host_root
        self.containers: dict[str, Container] = {}
        self.ip_index: dict[str, str] = {}
        self.mntns_index: dict[int, str] = {}
        self.edges: dict[tuple[str, str, int], Edge] = {}
        self.history = deque(maxlen=history)
        self.subnet = None
        self._throttled: dict[tuple[str, str], float] = {}
        self._last_feed: dict[str, float] = {}

    # --- inventory ---------------------------------------------------------

    def set_subnet(self, subnet):
        self.subnet = subnet

    def spawned(self) -> int:
        from .config import CORE_STACK

        core = {c.name for c in CORE_STACK}
        return sum(1 for c in self.containers.values() if c.name not in core)

    def container_payload(self, container: Container) -> dict:
        return {
            "id": container.id,
            "name": container.name,
            "ip": container.ip,
            "image": container.image,
            "role": container.role,
            "role_label": self.i18n.dual_role(container.role),
        }

    def snapshot_containers(self) -> list:
        return [self.container_payload(c) for c in
                sorted(self.containers.values(), key=lambda c: c.name)]

    def sync(self, containers: list[Container]):
        """Replace the inventory; return (created, deleted, disconnects)."""
        incoming = {c.id: c for c in containers}
        deleted = [c for cid, c in self.containers.items()
                   if cid not in incoming]
        created = [c for cid, c in incoming.items()
                   if cid not in self.containers]

        gone = {c.id for c in deleted}
        for container in deleted:
            if container.role == "internet":
                gone.add(INTERNET)
            self.containers.pop(container.id, None)
            self.ip_index.pop(container.ip, None)
        self.mntns_index = {inode: cid for inode, cid in
                            self.mntns_index.items() if cid not in gone}

        disconnects = []
        for key, edge in list(self.edges.items()):
            if edge.src in gone or edge.dst in gone:
                disconnects.append(self._disconnect(edge))
                del self.edges[key]

        for container in incoming.values():
            self.containers[container.id] = container
            if container.ip:
                self.ip_index[container.ip] = container.id
        return created, deleted, disconnects

    def name_of(self, node_id: str) -> str:
        if node_id == INTERNET:
            return self.i18n.label("roles", "internet")
        container = self.containers.get(node_id)
        return container.name if container else node_id

    # --- classification ----------------------------------------------------

    def classify(self, addr: str):
        """Map an IP to a node id; None means the address is irrelevant."""
        addr = normalize_ip(addr)
        if not addr or addr.startswith("127.") or addr == "::1":
            return None
        node = self.ip_index.get(addr)
        if node:
            return INTERNET if self.containers[node].role == "internet" else node
        if self.subnet is not None and _in_subnet(addr, self.subnet):
            # gateway, aardvark-dns, containers not yet inventoried
            return None
        return INTERNET

    # --- container resolution ---------------------------------------------

    def resolve(self, event: dict):
        """Container id for a traced event, mntns fallback included."""
        runtime = event.get("runtime") or {}
        cid = runtime.get("containerId")
        mntns = event.get("mntns_id") or (event.get("proc") or {}).get("mntns_id")
        if cid in self.containers:
            if self.containers[cid].role == "internet":
                return None
            inode = mntns or _stat_mntns(self.host_root,
                                         runtime.get("containerPid"))
            if inode:
                self.mntns_index[int(inode)] = cid
            return cid
        if mntns:
            cid = self.mntns_index.get(int(mntns))
            if cid and cid in self.containers and self.containers[cid].role != "internet":
                return cid
        return None

    # --- TCP ---------------------------------------------------------------

    def observe_connect(self, event: dict, ts: float, now: float | None = None):
        """trace_tcp connect: register/refresh the edge eagerly, emit a feed entry."""
        ends = self._ends(event)
        if ends is None:
            return None, []
        seen_at = time.time() if now is None else now
        messages = []
        if ends not in self.edges:
            self.edges[ends] = Edge(*ends, last_seen=seen_at)
            messages.append(self._connect(self.edges[ends]))
        else:
            self.edges[ends].last_seen = seen_at
        src = self.resolve(event)
        feed = None
        if src:
            feed = self.feed("tcp", src, ts, src=ends[0], dst=ends[1],
                             port=ends[2])
        return feed, messages

    def observe_accept(self, event: dict, ts: float):
        cid = self.resolve(event)
        if not cid:
            return None
        ends = self._ends(event)
        if ends is None:
            return None
        return self.feed("tcp", cid, ts, src=ends[0], dst=ends[1],
                         port=ends[2])

    def observe_close(self, event: dict, ts: float):
        cid = self.resolve(event)
        if not cid:
            return None
        ends = self._ends(event)
        if ends is None:
            return None
        return self.feed("close", cid, ts, src=ends[0], dst=ends[1],
                         port=ends[2])

    def observe_top_tcp(self, rows: list, ts: float) -> list:
        totals: dict[tuple[str, str, int], int] = {}
        for row in rows:
            key = self._ends(row)
            if key is None:
                continue
            sent = int(row.get("sent_raw") or 0)
            received = int(row.get("received_raw") or 0)
            totals[key] = max(totals.get(key, 0), sent + received)

        messages = []
        for key, byte_count in totals.items():
            edge = self.edges.get(key)
            if edge is None:
                edge = Edge(*key, last_seen=ts)
                self.edges[key] = edge
                messages.append({"type": "connect", "src": edge.src,
                                 "dst": edge.dst, "port": edge.port, "ts": ts})
            edge.bytes += byte_count
            edge.last_seen = ts
            messages.append({"type": "packet", "src": edge.src,
                             "dst": edge.dst, "port": edge.port,
                             "bytes": byte_count, "ts": ts})
        return messages

    def tick(self, ts: float) -> list:
        messages = []
        for key, edge in list(self.edges.items()):
            if ts - edge.last_seen > self.edge_ttl:
                messages.append(self._disconnect(edge))
                del self.edges[key]
        return messages

    def links(self) -> list:
        now = time.time()
        return [{"src": e.src, "dst": e.dst, "port": e.port,
                 "bytes": e.bytes, "ts": now} for e in self.edges.values()]

    # --- feed --------------------------------------------------------------

    def feed(self, category: str, container_id: str, ts: float,
             meta: str = "", src: str | None = None, dst: str | None = None,
             port: int | None = None, name: str | None = None):
        container = self.containers.get(container_id)
        if container is None and name is None:
            return None
        if category not in ("create", "delete"):
            gap = (self.feed_gap * 3 if category in ("tcp", "close")
                   else self.feed_gap)
            last_cat = self._last_feed.get(category)
            if gap and last_cat is not None and ts - last_cat < gap:
                return None
            if self.throttle:
                key = (category, container_id)
                last = self._throttled.get(key)
                if last is not None and ts - last < self.throttle:
                    return None
                self._throttled[key] = ts
            if gap:
                self._last_feed[category] = ts
        payload = {
            "type": "ebpf",
            "category": category,
            "container_id": container_id,
            "container_name": name or container.name,
            "probe": category,
            "probe_label": self.i18n.dual_probe(category),
            "src": self.name_of(src) if src else None,
            "dst": self.name_of(dst) if dst else None,
            "port": port,
            "meta": meta,
            "ts": ts,
        }
        self.history.append(payload)
        return payload

    # --- helpers -----------------------------------------------------------

    def _ends(self, row: dict):
        src_ip = (row.get("src") or {}).get("addr", "")
        dst_ip = (row.get("dst") or {}).get("addr", "")
        src = self.classify(src_ip)
        dst = self.classify(dst_ip)
        if not src or not dst or src == dst:
            return None
        src_port = int((row.get("src") or {}).get("port") or 0)
        dst_port = int((row.get("dst") or {}).get("port") or 0)
        if dst_port < SERVER_PORT_LIMIT:
            return src, dst, dst_port
        if src_port < SERVER_PORT_LIMIT:
            return dst, src, src_port
        return None

    def _connect(self, edge: Edge) -> dict:
        return {"type": "connect", "src": edge.src, "dst": edge.dst,
                "port": edge.port, "ts": edge.last_seen}

    def _disconnect(self, edge: Edge) -> dict:
        return {"type": "disconnect", "src": edge.src, "dst": edge.dst,
                "port": edge.port, "ts": time.time()}


def normalize_ip(addr: str) -> str:
    return addr[7:] if addr.startswith("::ffff:") else addr


def _in_subnet(addr: str, subnet) -> bool:
    try:
        return ipaddress.ip_address(addr) in subnet
    except ValueError:
        return False


def _stat_mntns(host_root: str, pid):
    if not pid:
        return None
    try:
        return os.stat(f"{host_root}/proc/{pid}/ns/mnt").st_ino
    except OSError:
        return None
