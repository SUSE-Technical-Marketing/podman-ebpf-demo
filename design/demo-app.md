# Demo Application Design

## Purpose

The demo app exists solely to produce clear, rhythmic, realistic container activity covering all four traced eBPF event categories:

1. **TCP traffic** (short-lived HTTP requests + pooled Valkey/Postgres connections + external/Internet flow)
2. **`openat`** (job payload files written and read under `/tmp/jobs/`)
3. **`execve`** (short-lived worker subprocesses + new container entrypoints)
4. **Container create / delete** (initial startup, `POST /container`, `DELETE /container/{id}`, `POST /reset`)

## Image Composition

All custom Python roles share a single SLE BCI Python image (`localhost/ebpf-demo-app:latest`, `x86_64`) selected via CLI argument (`python /app/app.py <role>`), using only stdlib HTTP (`http.server`, `urllib.request`) plus pure-Python `redis` and `pg8000`—no C compiler needed at build time.

Backing services use official SUSE images:
- `registry.suse.com/suse/valkey:8.0`
- `registry.suse.com/suse/postgres` (verify exact tag e.g. `:16` or `:17` in Milestone 0)

## Core Stack (on `ebpf-demo` network)

Every demo container carries labels `com.suse.ebpf-demo=true` and `com.suse.ebpf-demo.role=<role>`.

| Container | Image | Role | Behavior & Traced Signals |
| :--- | :--- | :--- | :--- |
| `traffic-gen` | `ebpf-demo-app` | `traffic-gen` | Every ~1.5s sends a synthetic job POST to `http://api-gateway:8080/jobs` with `Connection: close` (emits crisp `tcp_connect` / `tcp_close` + traffic). |
| `api-gateway` | `ebpf-demo-app` | `api-gateway` | `ThreadingHTTPServer` on `:8080`. Pushes job JSON to `valkey-queue:6379` (`LPUSH` + `LTRIM 0 99`) and inserts a job record into `postgres-db:5432`. |
| `valkey-queue` | `suse/valkey:8.0` | `queue` | Job queue & result cache on `:6379`. |
| `postgres-db` | `suse/postgres` | `database` | Job status table on `:5432`. Started with `POSTGRES_HOST_AUTH_METHOD=trust` and `tmpfs` on `/var/lib/postgresql/data`. |
| `image-worker-1` | `ebpf-demo-app` | `worker` | `BRPOP` from `valkey-queue:6379` (**TCP**) -> writes payload to `/tmp/jobs/img_<id>.dat` (**`openat`**) -> runs `/usr/bin/sha256sum /tmp/jobs/img_<id>.dat` (**`execve`** + **`openat`**) -> unlinks temp file -> updates `postgres-db:5432` & `valkey-queue:6379` (**TCP**). |
| `wan-sink` | `ebpf-demo-app` | `internet` | Minimal HTTP echo server on `:8443`. Rendered as the dark Pine `Internet` card; protected from deletion. |

## Selectable Templates (`POST /container`)

- **`worker`** *(default)*: Spawns `image-worker-N`, which immediately joins the queue and draws arrows to `valkey-queue` and `postgres-db` while emitting `openat` + `execve`.
- **`load-gen`**: Spawns `traffic-gen-N`, increasing HTTP traffic into `api-gateway`.
- **`egress-client`**: Spawns `egress-client-N`, which periodically sends HTTP requests to `http://wan-sink:8443` so live traffic flows to the `Internet` card even in air-gapped booths.

## Resilience when core services are deleted

Visitors can delete any demo container (including `postgres-db` or `valkey-queue`) to see arrows vanish live:

- All Python roles wrap Valkey, Postgres, and HTTP calls in retry loops with short backoff (~1s) and **never exit on connection errors**, so deleting a dependency does not crash-loop sibling containers.
- `api-gateway` and `image-worker` initialize the Postgres schema lazily (`CREATE TABLE IF NOT EXISTS`) so they recover automatically after `POST /reset` or DB recreation without needing startup ordering sleeps.
