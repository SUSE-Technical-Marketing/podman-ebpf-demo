#!/usr/bin/env bash
# Build every image and pack them into one archive for offline loading.
set -euo pipefail

OUT="${1:-ebpf-demo-offline.tar}"

cd "$(dirname "$0")/.."
podman build -t localhost/ebpf-demo-app:latest demo-app
podman build -t localhost/ebpf-demo-visualizer:latest .

for image in registry.suse.com/suse/valkey:8.0 registry.suse.com/suse/postgres:18; do
  podman image exists "$image" || podman pull --arch amd64 "$image"
done

podman save -m -o "$OUT" \
  localhost/ebpf-demo-visualizer:latest \
  localhost/ebpf-demo-app:latest \
  registry.suse.com/suse/valkey:8.0 \
  registry.suse.com/suse/postgres:18
echo "Wrote $OUT. On the booth machine: podman load -i $OUT && deploy/start.sh"
