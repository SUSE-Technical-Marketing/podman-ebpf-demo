# Backend Design

## Runtime, Dependencies & CLI

- **Stack**: Python 3.11+ with `aiohttp` as the sole third-party dependency (wheel-backed versions so container builds need no C compiler).
- **CLI flags**: `--lang` (default `ja`; `--lang none` disables the secondary language) and `--max-containers` (default `16`; total demo containers including the core stack). Operational parameters are constants or auto-discovered:
  - Bind address: `127.0.0.1:8080`
  - Podman socket: `/run/podman/podman.sock`
  - Network: `ebpf-demo`
  - Host filesystem root: `HOST_ROOT=/host` is set in the visualizer container image for `ig`.
  - **Container cap**: Set to `--max-containers` (default `16`, counting all demo containers including the core stack), clamped at startup to the discovered subnet's usable IPv4 addresses (`num_addresses - 3`).
- **Server-side rendering (`backend/i18n.py`, `backend/app.py`)**:
  - Loads `backend/locales/<lang>.json` at startup.
  - Renders `frontend/index.html` using stdlib `string.Template` + `html.escape`, embedding dual-language labels (primary text followed by a space and a secondary `<span>` tagged with `lang="<lang>"`), the template `<select>` options, the bottom eBPF Sources bar, and the feed filter dropdown controls (category chips and plain dual-language defaults/placeholders).
  - Translates dynamic labels (container roles, feed descriptions) before broadcasting over `WS /events`.

## Podman Integration (`backend/podman.py`)

Communicates over `/run/podman/podman.sock` via `aiohttp.UnixConnector`:

- **Offline guard**: At startup the backend verifies that all demo images exist locally (`GET /v4.0.0/libpod/images/{name}/exists`) and exits non-zero with the missing image name otherwise, so an offline demo never hangs on a pull.
- **Subnet auto-discovery**: Reads the IPv4 subnet from `GET /v4.0.0/libpod/networks/ebpf-demo/json` at startup to filter out unindexed in-subnet IPs (such as the `aardvark-dns` gateway or starting containers) so they are not classified as `"internet"`.
- **Container inventory**: Re-lists demo containers via the compat endpoint `GET /containers/json?filters={"label":["com.suse.ebpf-demo=true"]}` (which includes `NetworkSettings.Networks.<net>.IPAddress` and 64-char `Id`, stripping the leading `/` from `Names`) on startup and on every Podman `start`, `died`, or `remove` event (`GET /v4.0.0/libpod/events` with `ClientTimeout(total=None, sock_read=None)`), serialized by a dedicated sync lock and diffed to emit `container_create` and `container_delete`.
- **Startup & mutation serialization**: Startup runs fast preflight checks (network subnet and container cap, offline image check, initial inventory sync) before binding the HTTP server, then starts the Podman event stream and edge-TTL ticker immediately while seeding core containers concurrently and launching the `ig` tracers right after seeding completes (so the UI responds immediately and containers appear as they start, while `ig`'s initial container discovery catches every core container without racing startup). A single `asyncio.Lock` guards core seeding, `POST /container`, `DELETE /container/{id}`, and `POST /reset`. Core seeding removes any stale stopped container of the same name and creates/starts missing core containers concurrently (syncing inventory as each gets an IP); `POST /reset` likewise deletes existing demo containers concurrently before re-seeding. Every container is created from a `ContainerSpec` (image, role, command, env, tmpfs, `resource_limits.memory.limit`: `128 MiB` for Python roles and Valkey, `256 MiB` for Postgres). `CORE_STACK` and `SPAWN_TEMPLATES` share that spec; a template's `name` is a base, so spawned containers become `<base>-<n>` with the lowest unused `n` (`image-worker-2`, `traffic-gen-1`, `valkey-queue-1`, `postgres-db-1`).
- **Clean deletion**: Deletes containers via `DELETE /v4.0.0/libpod/containers/{id}?force=true&timeout=1&v=true` for fast teardown and anonymous volume cleanup.

## eBPF Tracing (`backend/ig_tracer.py`)

Spawns 4 `ig run` subprocesses with a raised `asyncio` line buffer (above the 64 KiB default to handle large `top_tcp` frames), gadget tags matching the installed `ig` version, and `--runtimes podman --podman-socketpath /run/podman/podman.sock --pull=never --verify-image=false`:

1. `trace_tcp`: JSON object per line (`type`: `connect` | `accept` | `close`, `src`, `dst`, `proc`, `runtime`, `timestamp`). Feeds `tcp_connect` / `tcp_close` events and eagerly registers active edges on `connect`.
2. `top_tcp --map-fetch-interval 1000ms`: JSON array per line of per-interval connection deltas (`src`, `dst`, `sent_raw`, `received_raw`). Drives active TCP edges and `packet` events, including pre-existing pooled connections.
3. `trace_open --filter fname~^/tmp/jobs/`: JSON object per line (`fname`, `flags`, `proc`, `runtime`, `timestamp`). Filtered in `ig` (and verified in Python before JSON parsing) to `fname` under `/tmp/jobs/` and tracked demo containers, keeping startup and OS/library/database file bursts from flooding stdout or starving the event loop. Emits category `openat`.
4. `trace_exec`: JSON object per line (`args`, `proc`, `runtime`, `timestamp`). Filtered to tracked demo containers; normalizes `ig`'s non-breaking space (`\u00a0`) separator in `args` to regular spaces. Emits category `exec`.

**Feed categories**: `openat` (trace_open), `exec` (trace_exec), `tcp` (trace_tcp `connect`/`accept`), `close` (trace_tcp `close`), `create` and `delete` (Podman inventory diffs for non-`internet` containers). `trace_tcp` events that stay inside a container or hit dropped IPs produce no feed entry.

**Container matching**: Matches `runtime.containerId` against Podman's 64-char container ID (ignoring `role == "internet"` so the offline `wan-sink` helper does not emit container-scoped eBPF entries).

**Crash-only supervision**: Drains both `stdout` and `stderr`, yielding periodically to the event loop when draining buffered stdout lines so no gadget burst can starve HTTP/WebSocket handlers. If any of the 4 core `ig` processes or the Podman event stream exits unexpectedly, the backend exits non-zero so Podman restarts the container.

## On-Demand Packet Capture (`backend/capture.py`)

Clicking a TCP flow arrow opens `WS /capture?src=<id>&dst=<id>&port=<port>`, managed by `CaptureManager`:

- **Single active capture**: Guarded by an `asyncio.Lock`; at most one `ig run tcpdump` subprocess runs at a time. Starting a new capture stops any previous one first (sending `{type: "ended", reason: "replaced"}`).
- **Server-side filter construction**: The backend validates `src` and `dst` against `State.containers` (or `"internet"`, rejecting `src == dst`, two `"internet"` endpoints, or invalid ports outside `1..65535`) and constructs `--pf` itself so no user-supplied BPF expressions reach `ig`:
  - Container-to-container: `ip host <src_ip> and ip host <dst_ip> and ip tcp port <port>`
  - Either end `"internet"`: `ip host <container_ip> and ip tcp port <port>` (covers both offline `wan-sink` and real external IPs).
- **Single-veth attachment**: Passes `--containername <name>` (preferring `dst` when concrete, else `src`) with `--snaplen 1024 -o json` and the cached `ig` version tag, so each packet is captured once in both directions without duplicates.
- **Stdlib Ethernet/IPv4/TCP decoding**: Parses hex `payload` frames with `struct.unpack` (respecting IPv4 total length to exclude Ethernet padding) into structured JSON (`ts`, `src_ip`, `src_port`, `dst_ip`, `dst_port`, `src_name`, `dst_name`, `direction`, `flags`, `ttl`, `win`, `seq`, `ack`, `size`, `payload_len`, `payload` sanitized to printable ASCII/newlines capped at 512 chars).
- **Non-fatal isolation & graceful teardown**: Unexpected exit of `ig tcpdump` reports `{type: "error"}` to the client without crashing the backend. Stopping a capture (on WS close, replacement, target container deletion, `POST /reset`, or server shutdown) sends `SIGTERM` and waits up to `3.0s` so `ig` cleanly detaches its TC BPF filter before escalating to `SIGKILL`.

## State & Edge Model (`backend/state.py`)

- **IP normalization**: Strips IPv4-mapped IPv6 prefixes (`::ffff:x.x.x.x` -> `x.x.x.x`).
- **IP classification**:
  1. Known demo container IP -> container ID (`role == "internet"` maps to `"internet"`).
  2. Loopback, self-edge, or unknown IP inside `ebpf-demo` subnet -> drop.
  3. Any other IP -> `"internet"`.
- **Throttling**: Telemetry feed entries are rate-limited per `(category, container_id)` and additionally by a per-category minimum gap (with `tcp` and `close` using 3× the base `feed_gap`), so the stream stays readable no matter how many containers are active while keeping syscalls (`openat`, `exec`) balanced against high-frequency TCP lifecycle events and preventing back-to-back `openat`/`exec` pairs from dropping each other. Lifecycle categories (`create`, `delete`) bypass both intervals so container creation and deletion events are never dropped. Both intervals are constructor arguments; tests that replay recorded fixtures disable them to observe every event.
- **Active edges**: Keyed by `(src_id, dst_id, dst_port)`.
  - Each `top_tcp` row is resolved to one directed `client -> server` edge by treating the endpoint with the port below `32768` as the server; both mirrored rows of a connection collapse onto the same edge key. Per tick an edge reports the largest `sent_raw + received_raw` of the batch. `"internet"` flows use the same rule, so a low `src.port` is inbound.
  - Emits `connect` on `WS /traffic` when an edge appears, `packet` on active ticks, and `disconnect` after an idle TTL (`5.0s`, refreshed on both `trace_tcp connect` and `top_tcp` ticks using wall-clock time) or immediately when either container is deleted.

## HTTP & WebSocket API

| Endpoint | Behavior |
| :--- | :--- |
| `GET /` | Server-rendered `index.html` (bilingual labels + template `<select>`). |
| `GET /static/*` | Static CSS, font, and vanilla JS files. |
| `WS /events` | Initial `{type: "snapshot", containers, events}`, then `container_create`, `container_delete`, and throttled eBPF feed entries `{type: "ebpf", category, container_id, container_name, probe_label, src, dst, port, meta, ts}`. `container_name`/`src`/`dst` are display names, `probe_label` is `{primary, secondary, lang}` (server-translated), `src`/`dst`/`port` are set for `tcp`/`close` entries. Containers carry `{id, name, ip, image, role, role_label}`. |
| `WS /traffic` | Initial `{type: "snapshot", links}`, then `{type: "connect"|"packet"|"disconnect", src, dst, port, bytes?, ts}`. |
| `WS /capture` | On-demand live packet capture for query params `src`, `dst`, `port`. Sends `{type: "started", src_name, dst_name, port}`, then decoded `{type: "packet", ...}` messages, and `{type: "ended", reason}` or `{type: "error", error}` on stop/failure. Returns `400`/`404` on invalid endpoints or port. |
| `POST /container` | Optional JSON `{"template": "random"|"worker"|"load-gen"|"queue"|"database"}` (default `random`; `random` chooses one of the concrete templates; `queue`/`database` spawn a Valkey/Postgres instance). Returns `201 {id, name, ip, image, role}`, or `429` at the container cap. |
| `DELETE /container/{id}` | Deletes any `com.suse.ebpf-demo=true` container (including DB/Valkey/API) except `wan-sink` (`role == "internet"`). Returns `204`, or `404` otherwise. |
| `POST /reset` | Deletes all `com.suse.ebpf-demo=true` containers (`v=true`) and recreates the core stack. Returns `200`. |

Each WebSocket client uses a bounded send queue (dropping oldest telemetry when full) and periodic WebSocket heartbeats.
