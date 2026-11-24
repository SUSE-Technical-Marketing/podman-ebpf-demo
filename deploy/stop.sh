#!/usr/bin/env bash
# Tear down the visualizer, every demo container and the demo network.
set -euo pipefail

[ "$EUID" -eq 0 ] || { echo "ERROR: run as root" >&2; exit 1; }

podman ps -aq --filter label=com.suse.ebpf-demo=true | xargs -r podman rm -f -v
podman rm -f ebpf-demo-visualizer >/dev/null 2>&1 || true
podman network rm -f ebpf-demo >/dev/null 2>&1 || true
echo "Demo stopped."
