"""Operational parameters. Everything the operator can tune lives here."""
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
    "queue": ContainerSpec("valkey-queue", VALKEY_IMAGE, "queue", WORKER_MB),
    "database": ContainerSpec("postgres-db", POSTGRES_IMAGE, "database", DB_MB,
                              env=("POSTGRES_HOST_AUTH_METHOD=trust",),
                              tmpfs=PGDATA),
}

CORE_IMAGES = tuple(dict.fromkeys(c.image for c in CORE_STACK))
DEFAULT_MAX_CONTAINERS = 16


@dataclass(frozen=True)
class Settings:
    lang: str = "ja"
    max_containers: int = DEFAULT_MAX_CONTAINERS
    bind: str = "127.0.0.1"
    port: int = 8080
    podman_socket: str = "/run/podman/podman.sock"
    network: str = "ebpf-demo"
    frontend_dir: Path = field(
        default_factory=lambda: Path(__file__).resolve().parent.parent / "frontend")
    # Minimum gap between two feed entries of the same (category, container).
    throttle: float = 0.8
    # Per-category minimum gap (tcp/close use 3x) so the stream stays readable
    # and balanced across syscalls and TCP events. Tests disable both.
    feed_gap: float = 0.5
    # An edge disappears after this long without a top_tcp tick.
    edge_ttl: float = 5.0
    # Tests drive the parsers directly instead of spawning ig.
    ig_enabled: bool = True
