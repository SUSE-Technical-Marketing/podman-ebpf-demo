# Backend Design

## Runtime, Dependencies & CLI

- **Stack**: Python 3.11+ with `aiohttp` as the sole third-party dependency (wheel-backed versions so container builds need no C compiler).
- **CLI flags**: `--lang` (default `ja`; `--lang none` disables the secondary language). Operational parameters are constants or auto-discovered:
  - Bind address: `127.0.0.1:8080`
  - Podman socket: `/run/podman/podman.sock`
  - Network: `ebpf-demo`
  - **Container cap**: Derived at startup from host `MemTotal` (`/proc/meminfo`), reserving headroom for the host, browser, visualizer, and core stack, dividing the remainder by the per-worker memory limit, and capping by the discovered subnet's usable IPv4 addresses.
- **Server-side rendering (`backend/i18n.py`, `backend/app.py`)**:
  - Loads `backend/locales/<lang>.json` at startup.
  - Renders `frontend/index.html` using stdlib `string.Template` + `html.escape`, embedding dual-language labels (secondary spans tagged with `lang="<lang>"`), the template `<select>` options, and the bottom eBPF Sources bar.
  - Translates dynamic labels (container roles, feed descriptions) before broadcasting over `WS /events`.

## Podman Integration (`backend/podman.py`)

Communicates over `/run/podman/podman.sock` via `aiohttp.UnixConnector`:

- **Subnet auto-discovery**: Reads the IPv4 subnet from `GET /v4.0.0/libpod/networks/ebpf-demo/json` at startup to filter out unindexed in-subnet IPs (such as the `aardvark-dns` gateway or starting containers) so they are not classified as `"internet"`.
- **Container inventory**: Re-lists demo containers via the compat endpoint `GET /containers/json?filters={"label":["com.suse.ebpf-demo=true"]}` (which includes `NetworkSettings.Networks.<net>.IPAddress` and 64-char `Id`, stripping the leading `/` from `Names`) on startup and on every Podman `start`, `died`, or `remove` event (`GET /v4.0.0/libpod/events` with `ClientTimeout(total=None, sock_read=None)`), diffing to emit `container_create` and `container_delete`.
- **Mutation serialization & memory limits**: A single `asyncio.Lock` guards startup seeding, `POST /container`, `DELETE /container/{id}`, and `POST /reset`. Every container is created with `resource_limits.memory.limit` (`128 MiB` for Python roles and Valkey, `256 MiB` for Postgres).
- **Clean deletion**: Deletes containers via `DELETE /v4.0.0/libpod/containers/{id}?force=true&timeout=1&v=true` for fast teardown and anonymous volume cleanup.

## eBPF Tracing (`backend/ig_tracer.py`)

Spawns 4 `ig run` subprocesses with a raised `asyncio` line buffer (above the 64 KiB default to handle large `top_tcp` frames), gadget tags matching the installed `ig` version, and `--runtimes podman --podman-socketpath /run/podman/podman.sock --pull=never --verify-image=false`:

1. `trace_tcp`: JSON object per line (`type`: `connect` | `accept` | `close`, `src`, `dst`, `proc`, `runtime`, `timestamp`). Feeds `tcp_connect` / `tcp_close` events and eagerly registers active edges on `connect`.
2. `top_tcp --map-fetch-interval 1000ms`: JSON array per line of per-interval connection deltas (`src`, `dst`, `sent_raw`, `received_raw`, `runtime`, `mntns_id`, `pid`, `comm`). Drives active TCP edges and `packet` events, including pre-existing pooled connections.
3. `trace_open`: JSON object per line (`fname`, `flags`, `proc`, `runtime`, `timestamp`). Filtered to tracked demo containers and allowlisted to `fname` under `/tmp/jobs/` to exclude OS, library, and database internals.
4. `trace_exec`: JSON object per line (`args`, `proc`, `runtime`, `timestamp`). Filtered to tracked demo containers; normalizes `ig`'s non-breaking space (`\u00a0`) separator in `args` to regular spaces.

**Container matching**: Matches `runtime.containerId` against Podman's 64-char container ID, with `mntns_id` matching against `/proc/<pid>/ns/mnt` as a fallback.

**Crash-only supervision**: Drains both `stdout` and `stderr`. If any `ig` process or the Podman event stream exits unexpectedly, the backend exits non-zero so Podman restarts the container.

## State & Edge Model (`backend/state.py`)

- **IP normalization**: Strips IPv4-mapped IPv6 prefixes (`::ffff:x.x.x.x` -> `x.x.x.x`).
- **IP classification**:
  1. Known demo container IP -> container ID (`role == "internet"` maps to `"internet"`).
  2. Loopback, self-edge, or unknown IP inside `ebpf-demo` subnet -> drop.
  3. Any other IP -> `"internet"`.
- **Active edges**: Keyed by `(src_id, dst_id, dst_port)`.
  - For inter-container `top_tcp` rows, processes the client row (`dst.port < 32768`, bytes `sent_raw + received_raw`) so each service link renders as one directed `client -> server` edge. For external (`"internet"`) rows, flips direction when `src.port < 32768` (inbound).
  - Emits `connect` on `WS /traffic` when an edge appears, `packet` on active ticks, and `disconnect` after a short idle TTL or immediately when either container is deleted.

## HTTP & WebSocket API

| Endpoint | Behavior |
| :--- | :--- |
| `GET /` | Server-rendered `index.html` (bilingual labels + template `<select>`). |
| `GET /static/*` | Static CSS, font, and vanilla JS files. |
| `WS /events` | Initial `{type: "snapshot", containers, events}`, then `container_create`, `container_delete`, and throttled eBPF feed entries `{type: "ebpf", category, container_id, probe, src, dst, meta, ts}`. |
| `WS /traffic` | Initial `{type: "snapshot", links}`, then `{type: "connect"|"packet"|"disconnect", src, dst, port, bytes?, ts}`. |
| `POST /container` | Optional JSON `{"template": "worker"|"load-gen"|"egress-client"}` (default `worker`). Returns `201 {id, name, ip, image, role}`, or `429` at the memory-derived cap. |
| `DELETE /container/{id}` | Deletes any `com.suse.ebpf-demo=true` container (including DB/Valkey/API) except `wan-sink` (`role == "internet"`). Returns `204`, or `404` otherwise. |
| `POST /reset` | Deletes all `com.suse.ebpf-demo=true` containers (`v=true`) and recreates the core stack. Returns `200`. |

Each WebSocket client uses a bounded send queue (dropping oldest telemetry when full) and periodic WebSocket heartbeats.
