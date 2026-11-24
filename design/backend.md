# Backend Design

## Runtime, Dependencies & CLI

- **Stack**: Python 3.11+ with `aiohttp` as the sole third-party dependency (pin wheel-backed versions so the container build needs no C compiler).
- **CLI flags**: Only `--lang` (default `ja`; `--lang none` disables secondary language). Everything else is a constant in code:
  - Bind address: `127.0.0.1:8080`
  - Podman socket: `/run/podman/podman.sock`
  - Network: `ebpf-demo`
  - Max demo containers: `12` (excluding `wan-sink`)
- **Server-side rendering (`backend/i18n.py`, `backend/app.py`)**:
  - Loads `backend/locales/<lang>.json` at startup.
  - Renders `frontend/index.html` using stdlib `string.Template` + `html.escape`—baking dual-language UI labels (secondary text wrapped with `lang="ja"`), the template `<select>` options, and the bottom eBPF Sources bar directly into HTML.
  - Dynamic labels sent over `WS /events` (container roles, feed descriptions) are translated before broadcast.

## Podman Integration (`backend/podman.py`)

Communicates over `/run/podman/podman.sock` via `aiohttp.UnixConnector`:

- **Subnet auto-discovery**: Queries `GET /v4.0.0/libpod/networks/ebpf-demo/json` at startup to read the IPv4 subnet (`subnets[0].subnet`). Used solely to drop unindexed in-subnet IPs (e.g., `aardvark-dns` gateway or starting containers) so they never flash as `"internet"`.
- **Container inventory**: Podman's `/libpod/containers/json` omits container IPs, and `create` events fire before networking is attached. Therefore, on startup and on every Podman `start`, `died`, or `remove` event (`GET /v4.0.0/libpod/events` with `ClientTimeout(total=None, sock_read=None)`), the backend re-lists containers via the compat endpoint `GET /containers/json?filters={"label":["com.suse.ebpf-demo=true"]}` (which includes `NetworkSettings.Networks.ebpf-demo.IPAddress`), diffs against the previous inventory, and emits `container_create` / `container_delete` events.
- **Core stack ownership & concurrency**: One `asyncio.Lock` guards startup seeding, `POST /container`, `DELETE /container/{id}`, and `POST /reset`.
- **Clean deletion**: Always calls `DELETE /v4.0.0/libpod/containers/{id}?force=true&t=1&v=true` so containers stop within ~1s and anonymous Valkey/Postgres volumes are never leaked.

## eBPF Tracing (`backend/ig_tracer.py`)

Spawns **4 `ig run` subprocesses** with `limit=8 * 2**20` (avoids `asyncio`'s 64 KiB `readline()` crash on large `top_tcp` lines), exact pinned gadget tags matching the installed `ig` version (`:vX.Y.Z`), and `--runtimes podman --podman-socketpath /run/podman/podman.sock --pull=never --verify-image=false`:

1. `trace_tcp`: Emits `tcp_connect` and `tcp_close` feed events and eagerly creates active edges on `connect`.
2. `top_tcp --map-fetch-interval 1000ms`: Drives active TCP edges and `packet` events (captures pre-existing pooled Valkey/Postgres connections that never emit a `connect` after startup).
3. `trace_open`: Filtered to tracked demo containers AND allowlisted to paths starting with `/tmp/jobs/` (avoids host noise, visualizer self-tracing, SLE 15 `/lib64/`, and Postgres/Valkey internal files).
4. `trace_exec`: Filtered to tracked demo containers; emits `execve` events (`comm` + `args`).

**Container matching**: Primary match is `runtime.containerId` / `runtime.containerName` from `ig`; if enrichment lags or fails on a freshly started container, fall back to matching `mntns_id` against `stat(/proc/<pid>/ns/mnt).st_ino`.

**Crash-only supervision**: Drain both `stdout` and `stderr`. If any `ig` process or the Podman event stream exits, terminate the backend process with a non-zero exit code so Podman restarts the container cleanly.

## State & Edge Model (`backend/state.py`)

- **IP normalization**: Strip IPv4-mapped IPv6 prefixes (`::ffff:10.x.x.x` -> `10.x.x.x`).
- **IP classification**:
  1. Matches a known demo container IP -> container ID (if `role == "internet"`, ID is `"internet"`).
  2. Loopback (`127.0.0.0/8`, `::1`), self-edge (`src == dst`), or unknown IP inside `ebpf-demo` subnet (gateway / starting container) -> drop.
  3. Any other IP (real external traffic when online) -> `"internet"`.
- **Active edges**: Keyed by `(src_id, dst_id, dst_port)`.
  - Created/refreshed by `top_tcp` rows with `sent > 0` (server side is the endpoint with port `< 32768`; avoids double-counting both ends of a bridge flow) and eagerly by `trace_tcp` `connect`.
  - Emit `connect` on `WS /traffic` when an edge first appears, `packet` on each active `top_tcp` tick, and `disconnect` when silent for 5s or immediately when either container is removed.

## HTTP & WebSocket API

| Endpoint | Behavior |
| :--- | :--- |
| `GET /` | Server-rendered `index.html` (dual-language + template `<select>`). |
| `GET /static/*` | Static CSS, subsetted font, and vanilla JS files. |
| `WS /events` | Sends initial `{type: "snapshot", containers, events}`, then `container_create`, `container_delete`, and rate-capped (~4/s) eBPF feed events `{type: "ebpf", category, container_id, probe, src, dst, meta, ts}`. |
| `WS /traffic` | Sends initial `{type: "snapshot", links}`, then `{type: "connect"|"packet"|"disconnect", src, dst, port, bytes?, ts}`. |
| `POST /container` | Optional JSON `{"template": "worker"|"load-gen"|"egress-client"}` (default `worker`). Enforces `MAX_CONTAINERS=12` (`429`). Returns `201 {id, name, ip, image, role}`. |
| `DELETE /container/{id}` | Requires label `com.suse.ebpf-demo=true` and `role != "internet"`. Deletes *any* demo container (including DB/Valkey/API) with `force=true&t=1&v=true`. Returns `204`, or `404` otherwise. |
| `POST /reset` | Deletes all `com.suse.ebpf-demo=true` containers (`v=true`) and recreates the core stack. Returns `200`. |

Each WebSocket client uses a bounded `asyncio.Queue(maxsize=200)` (dropping oldest telemetry if full) and `heartbeat=20`.
