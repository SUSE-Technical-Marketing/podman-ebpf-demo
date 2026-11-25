#!/usr/bin/env bash
# Record real Inspektor Gadget + Podman JSONL fixtures on SLE 15 SP7 (or Tumbleweed).
# Run as root: sudo ./scripts/record-fixtures.sh [output-dir]
set -euo pipefail

OUT_DIR="${1:-recorded-fixtures}"
SOCK="/run/podman/podman.sock"
NET="ebpf-demo-rec"
BASE_IMAGE="${BASE_IMAGE:-registry.suse.com/bci/python:3.11}"

[[ $EUID -eq 0 ]] || { echo "ERROR: run as root (needed for eBPF and rootful podman)" >&2; exit 1; }
for bin in podman curl ig; do
  if ! command -v "$bin" >/dev/null 2>&1; then
    echo "ERROR: missing required command: $bin" >&2
    if [[ "$bin" == "ig" ]]; then
      echo 'Install ig (x86_64): IG_VER=v0.58.0 && curl -sL "https://github.com/inspektor-gadget/inspektor-gadget/releases/download/${IG_VER}/ig-linux-amd64-${IG_VER}.tar.gz" | tar -xz -C /usr/local/bin ig' >&2
    fi
    exit 1
  fi
done
[[ -S "$SOCK" ]] || { echo "ERROR: $SOCK missing. Run: systemctl enable --now podman.socket" >&2; exit 1; }

IG_TAG="${IG_TAG:-$(ig version 2>/dev/null | sed -n 's/.*\(v[0-9]\+\.[0-9]\+\.[0-9]\+\).*/\1/p' | head -n1)}"
[[ -n "$IG_TAG" ]] || { echo "ERROR: could not parse ig version; set IG_TAG=vX.Y.Z" >&2; exit 1; }

mkdir -p "$OUT_DIR"
PIDS=()

cleanup() {
  for pid in "${PIDS[@]:-}"; do
    kill "$pid" 2>/dev/null || true
  done
  wait 2>/dev/null || true
  podman rm -f -v rec-worker rec-server >/dev/null 2>&1 || true
  podman network rm -f "$NET" >/dev/null 2>&1 || true
}
trap cleanup EXIT

echo "==> Collecting host diagnostics"
{
  echo "=== os-release ==="; cat /etc/os-release || true
  echo "=== kernel ==="; uname -a
  echo "=== btf ==="; ls -lh /sys/kernel/btf/vmlinux 2>&1 || true
  echo "=== lockdown ==="; cat /sys/kernel/security/lockdown 2>&1 || true
  echo "=== podman ==="; podman --version
  podman info --format 'NetworkBackend={{.Host.NetworkBackend}} OCIRuntime={{.Host.OCIRuntime.Name}} CgroupVersion={{.Host.CgroupsVersion}}'
  echo "=== rpms ==="; rpm -q podman netavark aardvark-dns runc crun 2>&1 || true
  echo "=== systemd ==="
  for u in podman.socket firewalld netavark-firewalld-reload.service; do
    printf '%s: %s\n' "$u" "$(systemctl is-active "$u" 2>&1 || true)"
  done
  echo "=== ig ==="; ig version
  echo "IG_TAG=$IG_TAG"
} > "$OUT_DIR/host_info.txt"

BACKEND="$(podman info --format '{{.Host.NetworkBackend}}')"
[[ "$BACKEND" == "netavark" ]] || { echo "ERROR: NetworkBackend is '$BACKEND', expected 'netavark'" >&2; exit 1; }

echo "==> Pre-pulling pinned gadgets (:$IG_TAG) and base image ($BASE_IMAGE)"
for g in trace_tcp top_tcp trace_open trace_exec; do
  ig image pull "ghcr.io/inspektor-gadget/gadget/${g}:${IG_TAG}"
done
podman image exists "$BASE_IMAGE" || podman pull "$BASE_IMAGE"

echo "==> Creating temporary network $NET"
podman network rm -f "$NET" >/dev/null 2>&1 || true
podman network create --driver bridge "$NET" >/dev/null
curl -sf --unix-socket "$SOCK" "http://d/v4.0.0/libpod/networks/${NET}/json" > "$OUT_DIR/podman_network.json"

echo "==> Starting Podman event stream and pre-existing rec-server"
curl -sN --unix-socket "$SOCK" \
  'http://d/v4.0.0/libpod/events?filters=%7B%22label%22%3A%5B%22com.suse.ebpf-demo%3Dtrue%22%5D%7D' \
  > "$OUT_DIR/podman_events.jsonl" &
PIDS+=($!)

podman run -d --replace --name rec-server --network "$NET" \
  -l com.suse.ebpf-demo=true -l com.suse.ebpf-demo.role=api-gateway \
  "$BASE_IMAGE" python3 -m http.server 8080 >/dev/null
sleep 1

echo "==> Starting 4 offline ig run tracers (--pull=never --verify-image=false)"
IG_COMMON=(--runtimes podman --podman-socketpath "$SOCK" --pull=never --verify-image=false -o json)

ig run "ghcr.io/inspektor-gadget/gadget/trace_tcp:${IG_TAG}" "${IG_COMMON[@]}" \
  > "$OUT_DIR/trace_tcp.jsonl" 2> "$OUT_DIR/trace_tcp.err" &
PIDS+=($!)

ig run "ghcr.io/inspektor-gadget/gadget/top_tcp:${IG_TAG}" --map-fetch-interval 1000ms "${IG_COMMON[@]}" \
  > "$OUT_DIR/top_tcp.jsonl" 2> "$OUT_DIR/top_tcp.err" &
PIDS+=($!)

ig run "ghcr.io/inspektor-gadget/gadget/trace_open:${IG_TAG}" "${IG_COMMON[@]}" \
  > "$OUT_DIR/trace_open.jsonl" 2> "$OUT_DIR/trace_open.err" &
PIDS+=($!)

ig run "ghcr.io/inspektor-gadget/gadget/trace_exec:${IG_TAG}" "${IG_COMMON[@]}" \
  > "$OUT_DIR/trace_exec.jsonl" 2> "$OUT_DIR/trace_exec.err" &
PIDS+=($!)

sleep 3

echo "==> Spawning rec-worker (while ig is running) to emit TCP + openat + execve"
podman run -d --replace --name rec-worker --network "$NET" \
  -l com.suse.ebpf-demo=true -l com.suse.ebpf-demo.role=worker \
  "$BASE_IMAGE" python3 -c '
import os, subprocess, time, urllib.request
os.makedirs("/tmp/jobs", exist_ok=True)
for i in range(1, 20):
    p = f"/tmp/jobs/img_{i}.dat"
    with open(p, "wb") as f:
        f.write(b"suse-ebpf-demo-" * 64)
    subprocess.run(["/usr/bin/sha256sum", p], check=True, stdout=subprocess.DEVNULL)
    os.unlink(p)
    req = urllib.request.Request("http://rec-server:8080/", headers={"Connection": "close"})
    with urllib.request.urlopen(req, timeout=3) as r:
        r.read()
    time.sleep(1.5)
' >/dev/null

sleep 5
echo "==> Snapshotting Podman container APIs and mntns inode"
curl -sf --unix-socket "$SOCK" \
  'http://d/containers/json?filters=%7B%22label%22%3A%5B%22com.suse.ebpf-demo%3Dtrue%22%5D%7D' \
  > "$OUT_DIR/podman_containers_compat.json"
curl -sf --unix-socket "$SOCK" \
  'http://d/v4.0.0/libpod/containers/json?filters=%7B%22label%22%3A%5B%22com.suse.ebpf-demo%3Dtrue%22%5D%7D' \
  > "$OUT_DIR/podman_containers_libpod.json"
curl -sf --unix-socket "$SOCK" \
  'http://d/v4.0.0/libpod/containers/rec-worker/json' \
  > "$OUT_DIR/podman_inspect_worker.json"
WPID="$(podman inspect -f '{{.State.Pid}}' rec-worker)"
stat -L --format='%i' "/proc/${WPID}/ns/mnt" > "$OUT_DIR/worker_mntns.txt"

sleep 5
echo "==> Deleting rec-worker via Podman API (measuring delete speed + capturing stop/remove)"
T0=$(date +%s)
curl -sf -X DELETE --unix-socket "$SOCK" \
  'http://d/v4.0.0/libpod/containers/rec-worker?force=true&timeout=1&v=true' >/dev/null
T1=$(date +%s)
echo "delete_seconds=$((T1 - T0))" >> "$OUT_DIR/host_info.txt"

sleep 2
echo "==> Done. Recorded files in $OUT_DIR:"
wc -l "$OUT_DIR"/*.jsonl "$OUT_DIR"/*.err 2>/dev/null || true
ls -lh "$OUT_DIR"
