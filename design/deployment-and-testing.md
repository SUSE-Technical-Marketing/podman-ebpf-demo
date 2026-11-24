# Deployment & Testing Design

## Target Platform (`x86_64`)

- **SLE 15 SP7+**: Kernel 6.4+ with BTF, cgroups v2, Podman 4.9.5, `netavark` 1.12.2, `aardvark-dns` 1.12.2, `runc`. No Quadlets.
- **openSUSE Tumbleweed**: Kernel 6.x with BTF, Podman 5.x/6.x, `netavark` 2.x, `crun`.
- **Network backend**: `netavark` is required (CNI lacks `aardvark-dns` container name resolution).

## Offline Container Packaging

### Visualizer (`Containerfile`)
- Base: `registry.suse.com/bci/python:3.11` (or `3.12`), `x86_64`.
- Installs pinned `aiohttp` and copies `backend/` and `frontend/`.
- Installs the pinned `ig` v0.58.0 (`linux-amd64`) binary and pre-pulls all 4 gadgets at tag `v0.58.0` into `/var/lib/ig/oci-store` (the backend still derives the tag from `ig version` so bare-metal hosts with another ig work):
  - `ghcr.io/inspektor-gadget/gadget/trace_tcp:<ig-version>`
  - `ghcr.io/inspektor-gadget/gadget/top_tcp:<ig-version>`
  - `ghcr.io/inspektor-gadget/gadget/trace_open:<ig-version>`
  - `ghcr.io/inspektor-gadget/gadget/trace_exec:<ig-version>`
- `ENTRYPOINT ["python3", "-m", "backend.app"]` so CLI flags (`--lang ja`, `--lang none`) pass straight through.

### Offline Export (`deploy/export-offline.sh`)
Builds/pulls all 4 `x86_64` images using fully qualified references (`localhost/ebpf-demo-visualizer:latest`, `localhost/ebpf-demo-app:latest`, `registry.suse.com/suse/valkey:8.0`, `registry.suse.com/suse/postgres:18`) and saves them into a single archive via `podman save -m` for offline `podman load`.

## Deployment Scripts (`deploy/`)

- **`deploy/start.sh`**:
  1. Checks root, active `podman.socket`, and `NetworkBackend == netavark` (fails fast with instructions if not; never resets Podman).
  2. Creates the `ebpf-demo` bridge network if missing.
  3. Starts the visualizer container. The host root is mounted for host `/proc` reads, and `/run/podman` is mounted as a directory so `/run/podman/podman.sock` stays valid across `podman.socket` restarts:
     ```sh
     podman run -d --replace --restart=always --name ebpf-demo-visualizer \
       --privileged --pid=host --cgroupns=host --network=host \
       -e HOST_ROOT=/host -v /:/host \
       -v /run/podman:/run/podman --pull=never \
       localhost/ebpf-demo-visualizer:latest --lang ja
     ```
  4. The backend automatically seeds the core demo containers on `ebpf-demo` with `--pull=never`.
- **`deploy/stop.sh`**: Removes all `com.suse.ebpf-demo=true` containers (`rm -f -v`), `ebpf-demo-visualizer`, and the `ebpf-demo` network.
- **Bare metal**: Install `ig` and `aiohttp` on the host and run `python3 -m backend.app --lang ja` as root.
- **firewalld note**: On SLE 15 SP7, `netavark-firewalld-reload.service` is inactive by default while `firewalld` is active. If firewalld is reloaded while containers are running, run `podman network reload --all`.

## Testing Strategy

Favor integration tests over unit tests; no runtime mock mode is maintained.

### 1. Pre-Recorded Fixtures (`tests/fixtures/`)
Real `ig` JSONL outputs (`trace_tcp`, `top_tcp`, `trace_open`, `trace_exec`) and Podman API responses (`podman_network.json`, `podman_containers_compat.json`, `podman_events.jsonl`, `proc_meminfo.txt`) recorded via `scripts/record-fixtures.sh`, plus `top_tcp_egress_derived.jsonl`/`trace_tcp_egress_derived.jsonl` for external egress coverage.

### 2. Backend Integration Tests (`tests/test_integration.py`)
Runs the real `aiohttp` application against a fake Podman HTTP handler served on a Unix socket, with `ig` spawning disabled and the feed throttle off, and replays `tests/fixtures/` through the real parsers and state machine:
- `GET /` renders dual-language HTML (`--lang ja`), English-only HTML (`--lang none`), template `<select>`, and eBPF Sources bar.
- `WS /events` delivers initial snapshots, container create/delete, allowlisted `openat`, normalized `execve`, and `tcp` events with `category` and `container_id`.
- `WS /traffic` delivers `connect`, `packet`, and TTL/delete `disconnect` across container and `"internet"` edges while dropping gateway/loopback traffic.
- `POST /container` covers every template (`worker`, `load-gen`, `egress-client`, `queue`, `database`), enforces the memory-derived container cap (`429`) and sets per-container memory limits; `DELETE /container/{id}` deletes core and spawned containers with `timeout=1&v=true` and returns `404` for non-demo containers and `wan-sink`; `POST /reset` restores the core stack cleanly under concurrent requests.

### 3. Runner (`Makefile`)
`make test` bootstraps `.venv` from `requirements.txt` and runs the integration tests, `make smoke` runs the live smoke test, `make demo-app`/`make visualizer` build the two images, `make record` wraps `scripts/record-fixtures.sh`, `make stop` tears the demo down.

### 4. Live End-to-End Smoke Test (`tests/smoke_e2e.sh`, `tests/smoke_ws.py`)
Runs offline on SLE 15 SP7 and Tumbleweed: executes `deploy/start.sh`, verifies live WebSocket telemetry (TCP + `openat` + `execve`) with `tests/smoke_ws.py` executed inside the visualizer image, spawns a container, deletes `postgres-db` (verifying fast teardown and no leaked volumes), triggers `POST /reset`, and checks recovery.
