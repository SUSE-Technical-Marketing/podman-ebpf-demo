# Visualizer image: aiohttp backend, SSR frontend, ig with a baked OCI store.
FROM registry.suse.com/bci/python:3.11

ARG IG_VERSION=v0.58.0

RUN set -exo pipefail; \
    zypper -n install --no-recommends curl tar gzip; \
     curl -fsSL "https://github.com/inspektor-gadget/inspektor-gadget/releases/download/$IG_VERSION/ig-linux-amd64-$IG_VERSION.tar.gz" \
    | tar -xz -C /usr/local/bin ig; \
    zypper clean -a; \
    pip install --no-cache-dir aiohttp==3.14.5

# Pull the gadgets at build time so the booth needs no network.
RUN set -e; \
    for gadget in trace_tcp top_tcp trace_open trace_exec tcpdump; do \
      ig image pull "ghcr.io/inspektor-gadget/gadget/$gadget:$IG_VERSION"; \
    done

ENV HOST_ROOT=/host
COPY backend/ /app/backend/
COPY frontend/ /app/frontend/
WORKDIR /app
ENTRYPOINT ["python3", "-m", "backend.app"]
