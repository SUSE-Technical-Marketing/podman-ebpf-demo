# System Overview

## Purpose & Scope

This is a conference-booth tech demo for Podman and eBPF on Linux. It visualizes live container topology, inter-container TCP flows, and kernel syscalls/lifecycle events side by side with SUSE branding.

Scope constraints:

- **Simplicity over security**: Localhost-only (`127.0.0.1:8080`), single consumer (the local browser), no authentication or rate-limiting middleware.
- **Cannot brick the host**: Only containers labeled `com.suse.ebpf-demo=true` can be deleted (non-demo IDs return `404`). Demo containers run with explicit memory limits, and the maximum container count is derived from host memory and subnet capacity.
- **Offline-first (`x86_64`)**: Zero runtime internet required—no CDNs, no runtime image pulls, pre-baked Inspektor Gadget OCI store, and a local `wan-sink` container so external traffic works offline as well as online.
- **Target OS**: SLE 15 SP7+ (Podman 4.9.5, netavark/aardvark-dns 1.12.2, kernel 6.4+) and openSUSE Tumbleweed. No Quadlets (unsupported on SLE 15).

## Architecture

```text
Browser (127.0.0.1:8080)
   │  GET / (SSR HTML), WS /events, WS /traffic, POST/DELETE /container, POST /reset
   ▼
Visualizer (aiohttp + 4x ig run, --network=host --pid=host --cgroupns=host --privileged)
   ├── Podman Unix Socket (/run/podman/podman.sock) ──► Container inventory, events, create/delete
   └── Linux Kernel eBPF (via ig) ──► trace_tcp, top_tcp, trace_open, trace_exec
          │
          ▼
   Podman bridge network: ebpf-demo (netavark)
   ┌─────────────┐   ┌─────────────┐   ┌──────────────┐   ┌────────────────┐
   │ traffic-gen │──►│ api-gateway │──►│ valkey-queue │◄──│ image-worker-N │
   └─────────────┘   └──────┬──────┘   └──────────────┘   └───────┬────────┘
                            │          ┌─────────────┐            │
                            └─────────►│ postgres-db │◄───────────┘
                                       └─────────────┘
   ┌───────────────┐                   ┌─────────────┐
   │ egress-client │──────────────────►│  wan-sink   │  (rendered as "Internet")
   └───────────────┘                   └─────────────┘
```

## Key Architectural Decisions

- **Podman events for container state, `ig` for eBPF telemetry**: Podman is the single source of truth for container inventory, labels, and IPs, avoiding enrichment races and an extra `ig` process.
- **`wan-sink` on `ebpf-demo`**: Placing `wan-sink` on the demo bridge network (labeled `role=internet`) avoids cross-network NAT, firewalld forwarding, and netavark isolation differences while still mapping real external IPs outside the `ebpf-demo` subnet to `"internet"` when online. A core `egress-client` keeps traffic flowing to it from boot.
- **Backend-only translations and templates**: Bilingual labels and container template options are rendered server-side into `index.html` via the `--lang` CLI flag. The frontend has no config endpoint or i18n logic.
- **Single owner for core containers**: The backend creates the core stack on startup (if absent) and on `POST /reset`, keeping container definitions in one place.
- **Crash-only recovery**: If any `ig` subprocess or Podman stream exits unexpectedly, the backend exits non-zero and Podman restarts the container (`--restart=always`).
- **No runtime mock mode**: Integration tests replay pre-recorded `ig` and Podman streams from `tests/fixtures/` directly through the real backend.

## Repository Layout

```text
├── backend/              # aiohttp server, Podman client, ig runners, state, locales/
├── frontend/             # SSR index.html, SUSE styles.css, CJK font, vanilla JS
├── demo-app/             # Role app for the demo containers + its Containerfile
├── deploy/               # start.sh, stop.sh, export-offline.sh
├── scripts/              # record-fixtures.sh
├── tests/                # Recorded fixtures, aiohttp integration tests, E2E smoke script
├── design/               # Current-state architecture & component design docs
│   └── reference-ui.html # Static mockup of the intended look (not shipped)
├── Containerfile         # Visualizer image (SLE BCI Python + ig + baked oci-store)
├── Makefile              # test / smoke / image builds / fixture recording
└── requirements.txt      # aiohttp + test dependencies for bare-metal runs
```
