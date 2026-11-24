# Frontend Design

## Principles & Offline Assets

- **Vanilla JS only**: Four small ES modules (`app.js`, `api.js`, `topology.js`, `feed.js`), no build step, no external JS/CSS frameworks.
- **Zero frontend config or i18n logic**: Bilingual text and template `<option>`s are server-rendered into `index.html`; dynamic strings arrive pre-formatted from the backend.
- **Offline assets**: Pure CSS using SUSE brand custom properties, inline SVGs for icons and the SUSE chameleon logo, and a small subsetted OFL Noto Sans JP `.woff2` bundled in `frontend/fonts/` (paired with `lang="ja"` on secondary spans so CJK renders reliably on minimal SLE kiosks).
- **Safe DOM updates**: All dynamic text is written with `textContent` (never `innerHTML`).

## SUSE Color Tokens (`frontend/styles.css`)

| Token | Hex | Usage |
| :--- | :--- | :--- |
| Pine | `#0c322c` | Top header, `Internet` card, arrowheads |
| Jungle | `#30ba78` | Active status dots, internal TCP arrows, `openat` / `create` accents, primary button |
| Mint | `#90ebcd` | Header secondary text & subtle accents |
| Fog / White | `#efefef` / `#ffffff` | Stage background & container cards |
| Waterhole | `#2453ff` | External/Internet TCP flows & `tcp` eBPF dots |
| Midnight | `#192072` | `exec()` eBPF dots & badges |
| Persimmon | `#fe7c3f` | `delete` / `close()` eBPF dots, destructive actions, reconnect warning |

## Layout

- **Top Header (Pine)**: SUSE logo, bilingual title/subtitle, live WebSocket/probe status dot, active container count.
- **Left Workspace (~68% width)**:
  - **Topology Stage**: Layered container cards above an SVG edge layer (`<g id="edges">`), TCP packet layer (`<g id="packets">`), and eBPF comet layer (`<g id="ebpf-dots">`).
  - **Bottom eBPF Sources Bar** (pinned inside bottom of stage): 5 live source badges—`openat()`, `exec()`, `create`, `tcp`, `delete/close`—acting as visual launch origins for incoming eBPF events.
  - **Lifecycle Controls Bar**: Server-rendered template `<select>`, **Create Container**, **Destroy Container** (enabled for any selected non-Internet container), and **Reset Demo**.
- **Right Sidebar (~32% width)**: Rolling 50-item eBPF event feed with Pause/Resume toggle.

## Container Cards & Positioning (`topology.js`)

- **Patched in place**: Cards are created/updated/removed by `data-container-id` rather than wiping `innerHTML`, preserving active drags and CSS enter/exit transitions.
- **Card content**: Status dot, container name, IP address, image name, and server-translated role label.
- **Stable positioning (no jarring reshuffles)**:
  - Core containers receive a deterministic left-to-right initial layout (`Internet` on left; `traffic-gen` -> `api-gateway` -> `valkey-queue` / `postgres-db` -> `image-worker-1`), positioned clear of the bottom eBPF Sources bar.
  - Deleting a container leaves remaining cards in place and frees its slot.
  - New containers are placed in the best non-overlapping grid slot scored by proximity to existing peers using measured post-render card dimensions (handles taller bilingual cards cleanly).
  - Any card can be dragged freely (clamped above the eBPF Sources bar); dragged positions stay pinned. Window resize gently clamps out-of-bounds cards.

## TCP Arrows & Packet Animation (`topology.js`)

- **Non-intersecting arrows**: Directed quadratic Bézier paths anchored at card edges with arrowheads. Opposite-direction links (`A -> B` and `B -> A`) use opposite normal signs. Candidate offsets (`0, ±70, ±140, ±210, ±280, ±360`) are tested against padded bounding boxes of all other cards; the first clear arc (or the one intersecting fewest boxes if crowded) is chosen.
- **Event-driven packet dots**: When `WS /traffic` delivers a `packet` message, spawn 1–3 SVG `<circle>` elements (log-scaled by bytes) staggered smoothly across the next 1s window on `<g id="packets">`. Dots advance via `requestAnimationFrame` using parametric `t ∈ [0, 1]` along the current path so dragging a card mid-flight stays smooth. Cap concurrent dots per edge (max 4) and drop new dots while `document.hidden`.

## eBPF Event Comet Dots (`topology.js`)

Inspired by `code.html`, refined for directness and visual polish:

- Whenever `WS /events` delivers an eBPF event with `category` (`openat`, `exec`, `create`, `tcp`, `delete`) and `container_id`:
  1. Pulse the matching source badge in the bottom eBPF Sources bar.
  2. Launch a colored dot along a **direct path** (straight line or subtle ~10px curve, never overshooting above the card) from the source badge to the target container card (~550ms ease-out).
  3. Render a **tapered comet tail**—a sleek SVG teardrop/wedge polygon filled with a `<linearGradient>` fading from full SUSE category color at the head to `opacity: 0` at the tail tip—instead of a flat-width stroke.
  4. Trigger a brief, subtle highlight on the target card's border upon arrival, then remove the SVG elements cleanly.
- Rate-cap concurrent comets per `(category, container_id)` and skip while `document.hidden`.

## Feed & Reconnect (`feed.js`, `api.js`)

- Feed prepends formatted entries (probe, timestamp, `src -> dst`, metadata) color-coded by category, capped at 50 DOM nodes, with Pause/Resume.
- `api.js` reconnects both WebSockets with exponential backoff on disconnect, updating the header status indicator and rehydrating full state from each socket's initial `snapshot` message.
