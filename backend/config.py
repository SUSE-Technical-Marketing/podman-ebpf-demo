"""Operational parameters. Everything the operator can tune lives here."""
import ipaddress
import os
from dataclasses import dataclass, field
from pathlib import Path

APP_IMAGE = "localhost/ebpf-demo-app:latest"
VALKEY_IMAGE = "registry.suse.com/suse/valkey:8.0"
POSTGRES_IMAGE = "registry.suse.com/suse/postgres:18"

LABEL_DEMO = "com.suse.ebpf-demo"
LABEL_ROLE = "com.suse.ebpf-demo.role"

WORKER_MB = 128
DB_MB = 256
PGDATA = "/var/lib/pgsql/data"


@dataclass(frozen=True)
class ContainerSpec:
    """One container definition; `name` is final for the core stack and the
    name base for spawn templates (`valkey-queue` -> `valkey-queue-1`)."""
    name: str
    image: str
    role: str
    memory_mb: int
    command: tuple = ()
    env: tuple = ()
    tmpfs: str | None = None


CORE_STACK = (
    ContainerSpec("wan-sink", APP_IMAGE, "internet", WORKER_MB,
                  ("python3", "/app/app.py", "internet")),
    ContainerSpec("egress-client", APP_IMAGE, "egress-client", WORKER_MB,
                  ("python3", "/app/app.py", "egress-client")),
    ContainerSpec("valkey-queue", VALKEY_IMAGE, "queue", WORKER_MB),
    ContainerSpec("postgres-db", POSTGRES_IMAGE, "database", DB_MB,
                  env=("POSTGRES_HOST_AUTH_METHOD=trust",), tmpfs=PGDATA),
    ContainerSpec("api-gateway", APP_IMAGE, "api-gateway", WORKER_MB,
                  ("python3", "/app/app.py", "api-gateway")),
    ContainerSpec("image-worker-1", APP_IMAGE, "worker", WORKER_MB,
                  ("python3", "/app/app.py", "worker")),
    ContainerSpec("traffic-gen", APP_IMAGE, "traffic-gen", WORKER_MB,
                  ("python3", "/app/app.py", "traffic-gen")),
)

SPAWN_TEMPLATES = {
    "worker": ContainerSpec("image-worker", APP_IMAGE, "worker", WORKER_MB,
                            ("python3", "/app/app.py", "worker")),
    "load-gen": ContainerSpec("traffic-gen", APP_IMAGE, "load-gen", WORKER_MB,
                              ("python3", "/app/app.py", "load-gen")),
    "egress-client": ContainerSpec("egress-client", APP_IMAGE, "egress-client",
                                   WORKER_MB,
                                   ("python3", "/app/app.py", "egress-client")),
    "queue": ContainerSpec("valkey-queue", VALKEY_IMAGE, "queue", WORKER_MB),
    "database": ContainerSpec("postgres-db", POSTGRES_IMAGE, "database", DB_MB,
                              env=("POSTGRES_HOST_AUTH_METHOD=trust",),
                              tmpfs=PGDATA),
}

CORE_IMAGES = tuple(dict.fromkeys(c.image for c in CORE_STACK))
HOST_RESERVE_MB = 2048


@dataclass(frozen=True)
class Settings:
    lang: str = "ja"
    bind: str = "127.0.0.1"
    port: int = 8080
    podman_socket: str = "/run/podman/podman.sock"
    network: str = "ebpf-demo"
    host_root: str = field(
        default_factory=lambda: os.environ.get("HOST_ROOT", "/").rstrip("/") or "/")
    frontend_dir: Path = field(
        default_factory=lambda: Path(__file__).resolve().parent.parent / "frontend")
    # Minimum gap between two feed entries of the same (category, container).
    throttle: float = 0.8
    # ...and between any two entries, so the stream stays readable however
    # many containers and categories are active. Tests disable both.
    feed_gap: float = 0.3
    # An edge disappears after this long without a top_tcp tick.
    edge_ttl: float = 2.5
    # Tests drive the parsers directly instead of spawning ig.
    ig_enabled: bool = True


def parse_memtotal_mb(meminfo: str) -> int:
    for line in meminfo.splitlines():
        if line.startswith("MemTotal:"):
            return int(line.split()[1]) // 1024
    raise ValueError("MemTotal missing from /proc/meminfo")


def compute_cap(memtotal_mb: int, subnet: ipaddress.IPv4Network) -> int:
    """How many containers POST /container may add on top of the core stack."""
    core_mb = sum(c.memory_mb for c in CORE_STACK)
    # Budget for the largest template, so a row of postgres spawns cannot
    # over-commit the memory the reserve was meant to protect.
    per_container = max(c.memory_mb for c in SPAWN_TEMPLATES.values())
    by_memory = (memtotal_mb - HOST_RESERVE_MB - core_mb) // per_container
    usable_ips = subnet.num_addresses - 2 - 1  # network, broadcast, gateway
    by_ips = usable_ips - len(CORE_STACK)
    return max(0, min(by_memory, by_ips))


def read_host_memtotal_mb(host_root: str) -> int:
    return parse_memtotal_mb(Path(host_root, "proc/meminfo").read_text())
