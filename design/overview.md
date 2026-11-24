# System Overview

## Purpose & Scope

This application is a conference-booth tech demo for Podman and eBPF on Linux. It visualizes live container topology, inter-container TCP flows, and kernel syscalls/lifecycle events side by side with SUSE branding.

Key scope constraints (from `README.md`):

- **Simplicity over security**: Localhost-only (`127.0.0.1:8080`), single consumer (the local browser), no authentication, no Origin checks, no rate-limiting middleware.
- **Cannot brick the host**: Only containers labeled `com.suse.ebpf-demo=true` can be deleted (non-demo IDs return `404`), and total demo containers are capped at `12`.
- **Offline-first (`x86_64` only)**: Zero runtime internet required—no CDNs, no runtime image pulls, pre-baked Inspektor Gadget OCI store, and a local `wan-sink` container so external traffic works offline as well as online.
- **Target OS**: SLE 15 SP7+ (kernel 6.4, Podman 4.9.5, netavark/aardvark-dns 1.12.2) and openSUSE Tumbleweed (Podman 5.x/6.x, netavark 2.x). No Quadlets (not usable on SLE 15).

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

## Cross-Cutting Decisions

- **Podman events for container state, `ig` for eBPF telemetry**: `ig` does not include container IPs or Podman labels in its container events. Using Podman's socket as the single source of truth for container inventory avoids race conditions and removes a redundant 5th `ig` process.
- **`wan-sink` on `ebpf-demo` instead of cross-network NAT**: Putting `wan-sink` on the same bridge network (labeled `role=internet`) eliminates cross-network masquerading, firewalld forwarding issues, and netavark 1.12 vs. 2.x isolation differences. Real external IPs outside the auto-discovered `ebpf-demo` subnet also map to `"internet"` when online.
- **Backend-only translations & templates**: All bilingual rendering and template options are rendered server-side into `index.html` via CLI flag `--lang`. No `GET /config` endpoint or frontend i18n code exists.
- **Single owner for core containers**: The backend spawns the core stack on startup (if absent) and on `POST /reset`, avoiding duplicated container definitions in shell scripts.
- **Crash-only recovery**: If any `ig` subprocess or Podman stream exits unexpectedly, the backend exits non-zero and Podman restarts the visualizer container (`--restart=always`).
- **No runtime mock mode**: Instead of maintaining a second mock backend, real `ig` + Podman streams are recorded into `tests/fixtures/` and replayed in integration tests.

## Repository Layout

```text
├── backend/              # aiohttp server, Podman client, ig runners, state, locales/ja.json
├── frontend/             # SSR index.html, SUSE styles.css, subsetted CJK font, vanilla JS
├── demo-app/             # Single SLE BCI Python image for all custom roles
├── deploy/               # start.sh, stop.sh, export-offline.sh
├── scripts/              # record-fixtures.sh (SLE 15 SP7 / Tumbleweed capture script)
├── tests/                # Pre-recorded fixtures, aiohttp integration tests, E2E smoke script
├── design/               # Architecture & component design docs
└── Containerfile         # Visualizer image (SLE BCI Python + ig + baked oci-store)
```
