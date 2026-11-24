# Demo Application Design

## Purpose

The demo app produces clear, rhythmic container activity covering all four traced eBPF event categories:

1. **TCP traffic**: Short-lived HTTP requests, pooled Valkey/Postgres connections, and external/Internet flows.
2. **`openat`**: Job payload files written and read under `/tmp/jobs/`.
3. **`execve`**: Short-lived worker subprocesses and new container entrypoints.
4. **Container create / delete**: Initial startup, `POST /container`, `DELETE /container/{id}`, and `POST /reset`.

## Images

All custom Python roles share one SLE BCI Python image (`localhost/ebpf-demo-app:latest`, `x86_64`) dispatched by CLI role argument (`python3 /app/app.py <role>`), using stdlib HTTP (`http.server`, `urllib.request`) plus pure-Python `redis` and `pg8000` (no C compiler needed).

Backing services use official SUSE images:
- `registry.suse.com/suse/valkey:8.0`
- `registry.suse.com/suse/postgres:18`

## Core Stack (on `ebpf-demo` network)

Every demo container carries labels `com.suse.ebpf-demo=true` and `com.suse.ebpf-demo.role=<role>`, plus a per-container memory limit.

| Container | Image | Memory Cap | Role | Behavior & Traced Signals |
| :--- | :--- | :--- | :--- | :--- |
| `traffic-gen` | `ebpf-demo-app` | `128 MiB` | `traffic-gen` | Periodically POSTs synthetic jobs to `http://api-gateway:8080/jobs` with `Connection: close` (`tcp_connect` / `tcp_close` + traffic). |
| `api-gateway` | `ebpf-demo-app` | `128 MiB` | `api-gateway` | `ThreadingHTTPServer` on `:8080`. Pushes job JSON to `valkey-queue:6379` (bounded via `LTRIM`) and records job rows in `postgres-db:5432`. |
| `valkey-queue` | `suse/valkey:8.0` | `128 MiB` | `queue` | Job queue and cache on `:6379`. |
| `postgres-db` | `suse/postgres:18` | `256 MiB` | `database` | Job status table on `:5432`, run with `POSTGRES_HOST_AUTH_METHOD=trust` and `tmpfs` on `/var/lib/pgsql/data` (SUSE's PGDATA path). |
| `image-worker-1` | `ebpf-demo-app` | `128 MiB` | `worker` | `BRPOP` from `valkey-queue:6379` (**TCP**) -> writes `/tmp/jobs/img_<id>.dat` (**`openat`**) -> runs `/usr/bin/sha256sum /tmp/jobs/img_<id>.dat` (**`execve`** + **`openat`**) -> unlinks temp file -> updates `postgres-db:5432` & `valkey-queue:6379` (**TCP**). |
| `wan-sink` | `ebpf-demo-app` | `128 MiB` | `internet` | Minimal HTTP echo server on `:8443`. Rendered as the dark Pine `Internet` card; protected from deletion. |
| `egress-client` | `ebpf-demo-app` | `128 MiB` | `egress-client` | `GET http://wan-sink:8443/` every couple of seconds, so the `Internet` card carries traffic from boot instead of idling until an egress client is spawned. |

## Selectable Templates (`POST /container`)

- **`worker`** *(default)*: Spawns `image-worker-N`, joining the queue and emitting TCP + `openat` + `execve`.
- **`load-gen`**: Spawns `traffic-gen-N`, increasing HTTP load into `api-gateway`.
- **`egress-client`**: Spawns `egress-client-N`, periodically contacting `http://wan-sink:8443` to drive live traffic to the `Internet` card offline.
- **`queue`**: Spawns `valkey-queue-N`, an additional Valkey instance on `:6379`.
- **`database`**: Spawns `postgres-db-N`, an additional Postgres instance on `:5432` with the same trust auth and tmpfs PGDATA as the core one.

Spawned `queue` and `database` instances are not decoration: `api-gateway`, `image-worker` and `load-gen` find them through peer discovery and spread their traffic over them (see Resilience).

## Resilience

- All Python roles retry Valkey, Postgres, and HTTP errors with short backoff and never exit on connection failure, so deleting `postgres-db` or `valkey-queue` breaks traffic arrows without crash-looping sibling containers.
- `api-gateway` and `image-worker` create the Postgres table lazily (`CREATE TABLE IF NOT EXISTS`) so they recover automatically after `POST /reset`.
- `demo-app/app.py` handles `SIGTERM` by exiting cleanly so container deletion is immediate.
