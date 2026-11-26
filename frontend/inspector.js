// On-demand TCP packet inspector rendered in the right sidebar.

const MAX_PACKETS = 150;

export class Inspector {
  constructor({ sidebar, view, flow, status, errorEl, list, emptyEl,
                plumbingToggle, backBtn, onClose }) {
    this.sidebar = sidebar;
    this.view = view;
    this.flowEl = flow;
    this.statusEl = status;
    this.errorEl = errorEl;
    this.list = list;
    this.emptyEl = emptyEl;
    this.plumbingToggle = plumbingToggle;
    this.onClose = onClose;
    this.active = false;
    this.count = 0;

    backBtn.addEventListener("click", () => this.onClose?.());
    plumbingToggle.addEventListener("change", () => {
      this.list.classList.toggle("show-plumbing", plumbingToggle.checked);
      this.updateEmpty();
    });
  }

  open(flowLabel) {
    this.active = true;
    this.sidebar.classList.add("inspecting");
    this.view.hidden = false;
    this.flowEl.textContent = flowLabel;
    this.setState("live", "");
    this.clear();
  }

  setFlow(flowLabel) {
    if (this.active) this.flowEl.textContent = flowLabel;
  }

  setState(state, detail = "") {
    this.statusEl.dataset.state = state;
    this.errorEl.textContent = detail || "";
    this.errorEl.hidden = !detail;
    this.updateEmpty();
  }

  close() {
    this.active = false;
    this.sidebar.classList.remove("inspecting");
    this.view.hidden = true;
    this.clear();
  }

  clear() {
    this.list.replaceChildren();
    this.count = 0;
    this.updateEmpty();
  }

  add(packet) {
    if (!this.active || !packet || packet.type !== "packet") return;
    const isPlumbing = !(packet.payload_len > 0);
    const item = document.createElement("li");
    item.className = isPlumbing ? "packet-item is-plumbing" : "packet-item";
    item.dataset.dir = packet.direction || "c2s";

    const meta = document.createElement("div");
    meta.className = "packet-meta";

    const dir = document.createElement("span");
    dir.className = "packet-dir";
    dir.textContent = (packet.src_name || packet.src_ip) + " -> " +
      (packet.dst_name || packet.dst_ip);

    const flags = document.createElement("span");
    flags.className = "packet-flags";
    flags.textContent = "[" + (packet.flags || ".") + "]";

    const ts = document.createElement("span");
    ts.className = "packet-ts";
    ts.textContent = formatTime(packet.ts);

    meta.append(dir, flags, ts);

    const headers = document.createElement("div");
    headers.className = "packet-headers";

    const addrLine = document.createElement("div");
    const sizeLabel = packet.payload_len > 0
      ? packet.payload_len + " B"
      : packet.size + " B wire";
    addrLine.textContent =
      packet.src_ip + ":" + packet.src_port + " -> " +
      packet.dst_ip + ":" + packet.dst_port + " · " + sizeLabel;

    const tcpLine = document.createElement("div");
    tcpLine.textContent =
      "TTL " + packet.ttl + " · WIN " + packet.win +
      " · SEQ " + packet.seq + " · ACK " + packet.ack;

    headers.append(addrLine, tcpLine);
    item.append(meta, headers);

    if (packet.payload_len > 0 && packet.payload) {
      const pre = document.createElement("pre");
      pre.className = "packet-payload";
      pre.textContent = packet.payload;
      item.append(pre);
    }

    this.list.prepend(item);
    this.count += 1;
    while (this.count > MAX_PACKETS) {
      this.list.lastElementChild?.remove();
      this.count -= 1;
    }
    this.updateEmpty();
  }

  updateEmpty() {
    if (this.statusEl.dataset.state === "ended") {
      this.emptyEl.hidden = true;
      return;
    }
    const showAll = this.plumbingToggle.checked;
    const hasVisible = showAll
      ? this.count > 0
      : Boolean(this.list.querySelector(".packet-item:not(.is-plumbing)"));
    this.emptyEl.hidden = hasVisible;
  }
}

function formatTime(epochSeconds) {
  const date = new Date((epochSeconds || 0) * 1000);
  const hh = String(date.getHours()).padStart(2, "0");
  const mm = String(date.getMinutes()).padStart(2, "0");
  const ss = String(date.getSeconds()).padStart(2, "0");
  const ms = String(date.getMilliseconds()).padStart(3, "0");
  return hh + ":" + mm + ":" + ss + "." + ms;
}
