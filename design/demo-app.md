# Demo Application Design

## Purpose

The demo app produces clear, rhythmic container activity covering all four traced eBPF event categories:

1. **TCP traffic**: Short-lived HTTP requests, persistent Valkey connections plus Postgres connections per request thread, and external/Internet flows.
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
| `api-gateway` | `ebpf-demo-app` | `128 MiB` | `api-gateway` | `ThreadingHTTPServer` on `:8080`. Pushes job JSON to one of the queue instances on `:6379` (bounded via `LTRIM`) and records job rows in one of the database instances on `:5432`. |
| `valkey-queue` | `suse/valkey:8.0` | `128 MiB` | `queue` | Job queue and cache on `:6379`. |
| `postgres-db` | `suse/postgres:18` | `256 MiB` | `database` | Job status table on `:5432`, run with `POSTGRES_HOST_AUTH_METHOD=trust` and `tmpfs` on `/var/lib/pgsql/data` (SUSE's PGDATA path). |
| `image-worker-1` | `ebpf-demo-app` | `128 MiB` | `worker` | Non-blocking `RPOP` from every queue instance (**TCP**) -> writes `/tmp/jobs/img_<id>.dat` (**`openat`**) -> runs `/usr/bin/sha256sum /tmp/jobs/img_<id>.dat` (**`execve`** + **`openat`**) -> unlinks temp file -> updates `postgres-db:5432` & `valkey-queue:6379` (**TCP**). |
| `wan-sink` | `ebpf-demo-app` | `128 MiB` | `internet` | Minimal HTTP echo server on `:8443`. Rendered as the dark Pine `Internet` card; protected from deletion. |
| `egress-client` | `ebpf-demo-app` | `128 MiB` | `egress-client` | `GET http://wan-sink:8443/` every couple of seconds, so the `Internet` card carries traffic from boot instead of idling until an egress client is spawned. |

## Selectable Templates (`POST /container`)

- **`worker`** *(default)*: Spawns `image-worker-N`, joining the queue and emitting TCP + `openat` + `execve`.
- **`load-gen`**: Spawns `traffic-gen-N`, increasing HTTP load into `api-gateway`.
- **`egress-client`**: Spawns `egress-client-N`, periodically contacting `http://wan-sink:8443` to drive live traffic to the `Internet` card offline.
- **`queue`**: Spawns `valkey-queue-N`, an additional Valkey instance on `:6379`.
- **`database`**: Spawns `postgres-db-N`, an additional Postgres instance on `:5432` with the same trust auth and tmpfs PGDATA as the core one.

Spawned `queue` and `database` instances are not decoration: `api-gateway` and `image-worker` find them through peer discovery and spread their traffic over them (see Peer Discovery).

## Peer Discovery

`valkey-queue` and `postgres-db` are name bases, not singletons. `api-gateway` and `image-worker` resolve the live list in a background thread every few seconds, probing `<base>-1..<base>-8` and going only one past the highest instance seen, so a missing instance costs at most one failed lookup per cycle instead of a burst of them. The cache starts with the core names, a peer that errors on connect is dropped immediately, and queue/database traffic is spread over whatever the list holds. Workers poll every queue without blocking, which keeps each queue's TCP edge inside the disconnect TTL instead of letting idle queues fade out.

## Resilience

- All Python roles retry Valkey, Postgres, and HTTP errors with short backoff and never exit on connection failure, so deleting a queue or database instance breaks traffic arrows without crash-looping sibling containers.
- `api-gateway` and `image-worker` create the job table lazily (`CREATE TABLE IF NOT EXISTS`) on whichever database instance they touch, so they recover automatically after `POST /reset` and after a new instance appears. An `UPDATE` may land on a different instance than the matching `INSERT` and then changes no row, which is harmless for the demo.
- `demo-app/app.py` handles `SIGTERM` by exiting cleanly so container deletion is immediate.
