# Frontend Design

## Principles & Offline Assets

- **Vanilla JS only**: Small ES modules (`app.js`, `api.js`, `topology.js`, `feed.js`, `inspector.js`), no build step, no external JS/CSS frameworks.
- **No frontend config or i18n logic**: Bilingual labels and template `<option>` elements are server-rendered into `index.html`; dynamic labels arrive pre-formatted from the backend.
- **Offline assets**: Pure CSS using SUSE brand custom properties, the official SUSE logo lockup (White-negative, i.e. white wordmark plus Jungle chameleon) and a chameleon favicon as offline SVG assets, monochrome inline SVG role icons sourced from Google Material Symbols Outlined (Apache 2.0, attributed in `frontend/topology.js`), and a subsetted OFL Noto Sans JP `.woff2` font in `frontend/fonts/` paired with `lang="ja"` on secondary spans separated by whitespace and spacing margins for reliable CJK rendering.
- **Safe DOM updates**: Dynamic text uses `textContent` (never `innerHTML`).

## SUSE Color Tokens (`frontend/styles.css`)

| Token | Hex | Usage |
| :--- | :--- | :--- |
| Pine | `#0c322c` | Header, `Internet` card, container role icons |
| Jungle | `#30ba78` | Active status dots, muted TCP arrows and packet dots, `openat` accents, primary button (darker shade `#1f7a4f` for `close()`) |
| Mint | `#90ebcd` | Header secondary text, `Internet` globe icon & subtle accents |
| Fog / White | `#efefef` / `#ffffff` | Stage background & container cards |
| Waterhole | `#2453ff` | `tcp` eBPF dots & badges |
| Midnight | `#192072` | `exec()` eBPF dots & badges |
| Persimmon | `#fe7c3f` | `create` eBPF dots, destructive actions, reconnect warning (darker shade `#c2491a` for `delete`) |

## Layout

- **Top Header (Pine)**: SUSE logo and bilingual title/subtitle on the left; live probe/WebSocket status dot (starting in the reconnecting state until both WebSockets open) and active container count (excluding the `Internet` node) on the right.
- **Left Workspace**:
  - **Topology Stage**: Draggable container cards layered with SVG groups for TCP arrows (`links`) and TCP packet dots (`packets`) behind cards, and eBPF event comets (`ebpf`) above non-dragged cards (below the sources bar and any actively dragged card) so comets remain visible across the stage.
  - **Bottom eBPF Sources Bar** (inside stage bottom): 6 live source badges—`openat()`, `exec()`, `create`, `tcp`, `close()`, `delete`—acting as visual launch origins for incoming eBPF events.
  - **Lifecycle Controls Bar**: Server-rendered template `<select autocomplete="off">` (defaulting to `random` with `selected`), **Create Container**, **Destroy Container** (enabled for any selected non-Internet container), and **Reset Demo**.
- **Right Sidebar**: Bounded rolling eBPF event feed by default; clicking a TCP arrow swaps the sidebar to the live **Packet Inspector** view while the eBPF feed keeps updating in the background.

## Container Cards & Positioning (`topology.js`)

- **In-place patching**: Cards are created, updated, and removed by `data-container-id`, preserving active drags and enter/exit transitions.
- **Card content**:
  - Container cards carry `data-role` and display a status dot, container name, monochrome inline SVG role icon (Material Symbols Outlined: `bolt` for `traffic-gen`/`load-gen`, `alt_route` for `api-gateway`, `layers` for `queue`, `database` for `database`, `settings` for `worker`), IP address, image name, and server-translated role label (`role_label`: primary + optional secondary span).
  - The `role === "internet"` node renders as an external `Internet` card (Pine background, Mint `public` globe icon, and server-translated `role_label` only—no container name, status dot, IP, or image). It is draggable, non-selectable for destruction, and excluded from the header container counter.
- **Grid placement**:
  - Core containers fill a column-major grid, two rows preferred (3×2) and one row added per column drop when the stage narrows: `traffic-gen`/`wan-sink`, `api-gateway`/`postgres-db`, `valkey-queue`/`image-worker-1`. Rows anchor to the top (a wrapping notice must not shuffle every card) and stay clear of the bottom eBPF Sources bar. Both column and row pitches use gaps clamped between a minimum and a maximum, so cards have generous horizontal and vertical breathing room without drifting across the stage, with vertical base height accounting for wrapped bilingual role labels and the late-loading CJK font.
  - Deleting a container leaves remaining cards in place and frees its slot.
  - Core containers take their grid slot when free; if a dragged card occupies that slot, they fall back to the same non-overlapping placement search anchored at the grid slot.
  - New containers use measured post-render card bounds to pick the closest collision-free slot to their peer: first checking grid-pitched cells around the peer, then scanning the full usable stage (with full gap clearance, then relaxed clearance) when dragged cards block the grid, and finally minimizing overlap area only if the stage is completely packed. Peers by role: `worker` -> `valkey-queue`/`postgres-db`, `queue` -> `valkey-queue`, `database` -> `postgres-db`, `load-gen` -> `api-gateway`.
  - Users can drag any card freely (clamped above the eBPF Sources bar); dragged positions stay pinned, and a resize re-grids only the cards nobody has dragged.

## TCP Arrows & Packet Animation (`topology.js`)

- **Non-intersecting clickable arrows**: Directed quadratic Bézier paths anchored at card edges with arrowheads, grouped (`<g class="link-group">`) with an invisible wide hit-target path (`stroke-width: 16`, `pointer-events: stroke`) so arrows are easy to click through `.cards { pointer-events: none }` while cards remain draggable (`.card { pointer-events: auto }`). At rest arrows render in muted Jungle green (including links to/from `Internet`), brighten on hover, and highlight in Waterhole blue (`#2453ff`) with a matching arrowhead while inspected. Opposite-direction edges prefer opposite arc sides (trying same-side offsets before flipping sides). Candidate normal offsets are sampled along the curve against padded bounding boxes of other cards and the stage bounds, retaining the current offset via hysteresis while it stays clear and in-bounds so dragging cards does not cause arrows to flicker or clip off-stage.
- **Event-driven packet dots**: Each `WS /traffic` `packet` message spawns 1–2 subtle Jungle green SVG `<circle>` dots (scaled logarithmically by bytes, staggered across the interval) animated in `Topology`'s shared `requestAnimationFrame` loop using parametric `t ∈ [0, 1]` along the link's cached live path so card drags keep dots attached to the arrow. Concurrent dots are capped globally and skipped while `document.hidden`.

## eBPF Event Comets & Lifecycle Animations (`topology.js`)

- Comets run in `Topology`'s shared `requestAnimationFrame` loop on the `#ebpf` layer above container cards and recompute their source badge origin and target card coordinates on every frame, so dragging a container or resizing the stage never causes an in-flight comet to miss (falling back to the last known target if a card disappears).
- All comet categories share a uniform circular head size and curve-following tapered tail sampled along the quadratic Bézier path using the analytic tangent: widest tucked behind the circular head and narrowing smoothly to a point at the trailing tip, shaded with a `userSpaceOnUse` `<linearGradient>` fading to transparent.
- **Telemetry comets (`openat`, `exec`, `tcp`, `close`)**: Pulse the matching source badge, fly to the target card's border, briefly highlight the card's border on arrival, and clean up on completion. Rate-capped per `(category, container_id)`, capped globally on concurrent comets, and skipped while `document.hidden`. Comet density is bounded by the throttled feed (see `backend.md`), not by the raw kernel event rate.
- **Create animation (`container_create`)**: Mounts the new container card hidden at `scale(0)` (suppressing TCP arrows to/from it until visible), pulses the `create` badge, and flies a `create` comet to the card's target center. On arrival, the card pops up from nothing (`scale(0) -> scale(1)`), flashes its border, and renders its links. The `Internet` node (`role === "internet"`), snapshot reconciliation, and hidden tabs skip the animation so cards appear immediately.
- **Destroy animation (`container_delete`)**: Immediately frees the container's inventory slot, clears its links and selection, disables pointer events on the card, pulses the `delete` badge, and flies a `delete` comet to the card's center. On arrival, the card shrinks into nothing (`scale(1) -> scale(0)`) and is removed from the DOM. The `Internet` node (`role === "internet"`), snapshot reconciliation, resets, and hidden tabs remove immediately.

## Feed, Filtering, Packet Inspector & Reconnect (`app.js`, `feed.js`, `inspector.js`, `api.js`)

- The feed maintains a bounded in-memory ring buffer of recent `ebpf` entries, prepends color-coded matching entries (server-translated probe label with a matching secondary span, timestamp, `src -> dst` when set, metadata text), caps rendered DOM length, and shows distinct empty states when waiting for events versus when an active filter matches nothing.
- **Event & Stage Filtering**:
  - A **Filter** button on the right side of the feed header toggles a floating filter dropdown containing multi-select color-coded **Event category** chips (unselected means all categories pass), a live-synced **Container** `<select>` (including `Internet`), a free-text **Search** input (case-insensitive substring over container name, metadata, endpoints, port, and probe label), and a single full-width action button.
  - Edits inside the dropdown stay staged until **Apply Filters** (or `Enter`) is triggered; applying or disabling filters keeps the dropdown open and updates the controls and button mode in place (clicking the header **Filter** button, clicking outside, pressing `Escape`, or opening the Packet Inspector closes the dropdown and discards unapplied edits). When filters are already applied and the dropdown matches the active filter, the button switches to **Disable Filters** to clear all criteria in one click; editing any field switches it back to **Apply Filters**.
  - While any filter is active, the header **Filter** button switches to a high-contrast Pine/White active style with a Jungle green count badge. Clicking container cards on the topology stage remains strictly for container selection/destruction and never interacts with filters.
  - Applied filters also visually dim (desaturate and reduce opacity on) non-matching elements in the live topology stage while keeping matching elements bright: excluded source badges dim and skip pulsing; non-matching eBPF comets dim and skip the arrival border flash (while `create`/`delete` card lifecycle animations still complete); non-matching TCP arrows and packet dots render muted gray at low opacity (keeping any actively inspected arrow highlighted); and container cards dim when excluded by a container filter or when a text filter matches neither the card's metadata nor an active matching link or recent matching feed event.
- Clicking a TCP arrow opens `WS /capture` via `api.js` and switches the right sidebar to the **Packet Inspector** (`inspector.js`) showing the active flow (`src -> dst:port`), a Back button (also triggered by `Escape` or clicking the active arrow again), and a **Show TCP control** toggle (unchecked by default so 0-byte `SYN`/`ACK`/`FIN` frames stay hidden until requested). Each packet entry displays color-coded direction (Waterhole for client→server, Jungle for server→client), TCP flags, millisecond timestamp, IP/TCP headers (`src:port -> dst:port`, `TTL`, `WIN`, `SEQ`, `ACK`, byte size), and a monospace payload preview when `payload_len > 0`.
- `api.js` reconnects `/events` and `/traffic` WebSockets with backoff, reflects connection state in the header badge, and rehydrates from each socket's initial `snapshot`. `WS /capture` is opened on demand without auto-reconnect.
