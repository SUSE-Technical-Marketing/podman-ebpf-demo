#!/usr/bin/env bash
# End-to-end smoke test on a real host. Needs root and a built visualizer image.
set -euo pipefail

cd "$(dirname "$0")/.."

VISUALIZER="localhost/ebpf-demo-visualizer:latest"
die() { echo "FAIL: $*" >&2; exit 1; }
run_py() {
  podman run --rm --network=host --entrypoint python3 \
    -v "$PWD/tests/smoke_ws.py:/smoke_ws.py:ro,z" \
    "$VISUALIZER" /smoke_ws.py "$@"
}

[ "$EUID" -eq 0 ] || die "run as root"

echo "==> starting the demo"
deploy/start.sh
trap 'echo "==> tearing down"; deploy/stop.sh' EXIT

echo "==> waiting for the visualizer"
for _ in $(seq 1 60); do
  curl -fsS -o /dev/null http://127.0.0.1:8080/ && break
  sleep 2
done
curl -fsS -o /dev/null http://127.0.0.1:8080/ || die "visualizer did not answer"

echo "==> waiting for live tcp + openat + execve telemetry"
if ! run_py telemetry; then
  podman logs --tail 40 ebpf-demo-visualizer >&2 || true
  die "no live telemetry"
fi

echo "==> verifying on-demand packet capture"
if ! run_py capture; then
  podman logs --tail 40 ebpf-demo-visualizer >&2 || true
  die "WS /capture failed"
fi

echo "==> spawning a container"
run_py create || die "POST /container failed"

echo "==> deleting postgres-db"
PGID="$(podman ps -aq --no-trunc --filter name=^postgres-db$)"
[ -n "$PGID" ] || die "postgres-db is not running"
PG_VOLUMES="$(podman inspect --format '{{range .Mounts}}{{if eq .Type "volume"}}{{.Name}} {{end}}{{end}}' "$PGID")"
START="$(date +%s)"
CODE="$(curl -s -o /dev/null -w '%{http_code}' -X DELETE \
  "http://127.0.0.1:8080/container/$PGID")"
ELAPSED=$(( $(date +%s) - START ))
[ "$CODE" = "204" ] || die "delete returned $CODE"
[ "$ELAPSED" -le 5 ] || die "deletion took $ELAPSED s"
for vol in $PG_VOLUMES; do
  podman volume exists "$vol" && die "delete leaked volume $vol"
done

echo "==> resetting the demo"
curl -fsS -X POST http://127.0.0.1:8080/reset -o /dev/null
COUNT="$(podman ps -aq --filter label=com.suse.ebpf-demo=true | wc -l)"
[ "$COUNT" -eq 6 ] || die "reset left $COUNT demo containers"

echo "==> OK"
