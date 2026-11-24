#!/usr/bin/env bash
# Start the demo on a rootful Podman host with netavark.
set -euo pipefail

LANG_CODE="${LANG_CODE:-ja}"
VISUALIZER="localhost/ebpf-demo-visualizer:latest"

die() { echo "ERROR: $*" >&2; exit 1; }

[ "$EUID" -eq 0 ] || die "run as root (rootful Podman)"
systemctl is-active --quiet podman.socket \
  || die "podman.socket is not active: systemctl enable --now podman.socket"

backend="$(podman info --format '{{.Host.NetworkBackend}}')"
[ "$backend" = "netavark" ] \
  || die "NetworkBackend is '$backend'; netavark is required (changing it recreates container networks, so this script will not touch Podman's config)"

podman image exists "$VISUALIZER" \
  || die "missing $VISUALIZER: podman load < ebpf-demo-offline.tar or run 'make visualizer'"

podman network exists ebpf-demo \
  || podman network create --driver bridge ebpf-demo

podman run -d --replace --restart=always --name ebpf-demo-visualizer \
  --privileged --pid=host --cgroupns=host --network=host \
  -e HOST_ROOT=/host -v /:/host \
  -v /run/podman:/run/podman --pull=never \
  "$VISUALIZER" --lang "$LANG_CODE"

echo "Demo running: http://127.0.0.1:8080/"
