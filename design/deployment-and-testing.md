# Deployment & Testing Design

## Target Platform Constraints (`x86_64` Only)

- **SLE 15 SP7**: Kernel 6.4 (BTF enabled), Podman 4.9.5, `netavark` 1.12.2, `aardvark-dns` 1.12.2, `runc`. No working Quadlets.
- **openSUSE Tumbleweed**: Rolling kernel 6.x, Podman 5.x/6.x, `netavark` 2.x, `crun`. Snapshot should be frozen on booth hardware after verification.
- **Network backend**: `netavark` is mandated (upgraded SLE 15 hosts may still default to CNI, which lacks `aardvark-dns` container DNS).

## Offline Container Packaging

### Visualizer (`Containerfile`)
- Base: `registry.suse.com/bci/python:3.11` (or `3.12`), `x86_64`.
- Installs pinned `aiohttp` wheels and copies `backend/` and `frontend/`.
- Downloads pinned `ig` (`linux-amd64`, version `vX.Y.Z`) and pre-pulls all 4 matching gadgets during build into `/var/lib/ig/oci-store`:
  - `ghcr.io/inspektor-gadget/gadget/trace_tcp:vX.Y.Z`
  - `ghcr.io/inspektor-gadget/gadget/top_tcp:vX.Y.Z`
  - `ghcr.io/inspektor-gadget/gadget/trace_open:vX.Y.Z`
  - `ghcr.io/inspektor-gadget/gadget/trace_exec:vX.Y.Z`
- `ENTRYPOINT ["python3", "-m", "backend.app"]` so CLI flags (`--lang ja`, `--lang none`) pass straight through.

### Offline Export (`deploy/export-offline.sh`)
Builds/pulls all 4 `x86_64` images using fully qualified names (`localhost/ebpf-demo-visualizer:latest`, `localhost/ebpf-demo-app:latest`, `registry.suse.com/suse/valkey:8.0`, `registry.suse.com/suse/postgres:16`) and bundles them into one archive via `podman save -m` for `podman load` on an air-gapped booth host.

## Deployment Scripts (`deploy/`, No Quadlets)

- **`deploy/start.sh`**:
  1. Verifies root, `systemctl is-active podman.socket`, and `podman info -f '{{.Host.NetworkBackend}}' == netavark` (fails fast with setup instructions if not; never resets Podman).
  2. Creates `ebpf-demo` bridge network if missing.
  3. Starts the visualizer container:
     ```sh
     podman run -d --replace --restart=always --name ebpf-demo-visualizer \
       --privileged --pid=host --cgroupns=host --network=host \
       -e HOST_ROOT=/host -v /:/host --pull=never \
       localhost/ebpf-demo-visualizer:latest --lang ja
     ```
  4. Backend automatically seeds the core demo containers on `ebpf-demo` using `--pull=never`.
- **`deploy/stop.sh`**: Removes all `com.suse.ebpf-demo=true` containers (`rm -f -v`), removes `ebpf-demo-visualizer`, and removes the `ebpf-demo` network.
- **Bare metal**: Install `ig` + `aiohttp` and run `python3 -m backend.app --lang ja` as root.
- **firewalld note on SLE 15 SP7**: Verify `netavark-firewalld-reload.service` is enabled; if firewalld reloads drop rules, run `podman network reload --all`.

## Integration-First Testing Strategy

Favor integration tests over unit tests; do not maintain a runtime mock mode.

### 1. Pre-Recorded Real Fixtures (`scripts/record-fixtures.sh` -> `tests/fixtures/`)
Run once in a SLE 15 SP7 VM (and Tumbleweed) to verify kernel/Podman assumptions and capture real JSONL streams:
- `host_info.txt`: kernel, BTF, lockdown, Podman/netavark versions, firewalld service.
- `podman_network.json`, `podman_containers_compat.json`, `podman_events.jsonl`.
- `trace_tcp.jsonl`, `top_tcp.jsonl`, `trace_open.jsonl`, `trace_exec.jsonl` (run offline with `--pull=never --verify-image=false` while a container spawns, writes `/tmp/jobs/`, execs `sha256sum`, makes TCP requests, and is deleted).

### 2. Automated Backend Integration Tests (`tests/test_integration.py`)
Boots the real `aiohttp` app wired to a fake Podman HTTP handler + fixture stream replayer from `tests/fixtures/`:
- `GET /` with `--lang ja` vs. `--lang none` renders expected bilingual HTML, template `<select>`, and eBPF Sources bar.
- `WS /events` delivers initial snapshot, container create/delete, allowlisted `openat`, `execve`, and `tcp` events with `category` and `container_id`.
- `WS /traffic` delivers `connect`, `packet`, and TTL/delete `disconnect` across container and `"internet"` edges while dropping gateway/loopback noise.
- `POST /container` (including `429` at cap 12), `DELETE /container/{id}` (core + spawned deleted with `v=true`; non-demo and `wan-sink` return `404`), and `POST /reset` under concurrent requests.

### 3. Live End-to-End Smoke Test (`tests/smoke_e2e.sh`)
Runs on SLE 15 SP7 and Tumbleweed with network unplugged: executes `deploy/start.sh`, verifies live WS telemetry (TCP + `openat` + `execve`), spawns a container, deletes `postgres-db` (`<2s`, zero leaked volumes), triggers `POST /reset`, and verifies full recovery.
