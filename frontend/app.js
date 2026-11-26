// Wiring: WebSockets, feed, topology and the lifecycle controls.

import { connectSocket, createContainer, destroyContainer, openCaptureSocket, resetDemo } from "./api.js";
import { Feed } from "./feed.js";
import { Inspector } from "./inspector.js";
import { Topology } from "./topology.js";

const statusEl = document.getElementById("probe");
const countEl = document.getElementById("container-count");
const noticeEl = document.getElementById("notice");
const destroyBtn = document.getElementById("btn-destroy");
const createBtn = document.getElementById("btn-create");
const resetBtn = document.getElementById("btn-reset");
const templateSelect = document.getElementById("template");

const socketState = { events: false, traffic: false };

function setSocketState(name, up) {
  socketState[name] = up;
  const healthy = socketState.events && socketState.traffic;
  statusEl.classList.toggle("is-down", !healthy);
}

function notice(text) {
  noticeEl.textContent = text || "";
  if (text) setTimeout(() => { if (noticeEl.textContent === text) noticeEl.textContent = ""; }, 4000);
}

let captureHandle = null;
let inspectedKey = null;

function stopInspection() {
  if (captureHandle) {
    captureHandle.close();
    captureHandle = null;
  }
  inspectedKey = null;
  topology.setInspected(null);
  inspector.close();
}

function startInspection(link) {
  if (inspectedKey === link.key) {
    stopInspection();
    return;
  }
  if (captureHandle) {
    captureHandle.close();
    captureHandle = null;
  }
  inspectedKey = link.key;
  topology.setInspected(link.key);
  const label = topology.labelFor(link.src) + " -> " +
    topology.labelFor(link.dst) + ":" + link.port;
  inspector.open(label);
  const currentKey = link.key;
  captureHandle = openCaptureSocket(link, {
    onMessage: (msg) => {
      if (inspectedKey !== currentKey) return;
      if (msg.type === "started") {
        inspector.setFlow(msg.src_name + " -> " + msg.dst_name + ":" + msg.port);
      } else if (msg.type === "packet") {
        inspector.add(msg);
      } else if (msg.type === "ended") {
        captureHandle = null;
        inspector.setState("ended");
      } else if (msg.type === "error") {
        captureHandle = null;
        inspector.setState("ended", msg.error || "capture failed");
      }
    },
    onClose: () => {
      if (inspectedKey !== currentKey) return;
      captureHandle = null;
      inspector.setState("ended");
    },
  });
}

const topology = new Topology({
  stage: document.getElementById("stage"),
  cards: document.getElementById("cards"),
  links: document.getElementById("links"),
  packets: document.getElementById("packets"),
  ebpf: document.getElementById("ebpf"),
  sources: document.getElementById("sources"),
  onSelect: (id) => {
    const container = id ? topology.selectedContainer() : null;
    destroyBtn.disabled = !container || container.role === "internet";
  },
  onInspectLink: startInspection,
});

const feed = new Feed(document.getElementById("feed"));

const inspector = new Inspector({
  sidebar: document.getElementById("sidebar"),
  view: document.getElementById("inspector"),
  flow: document.getElementById("inspector-flow"),
  status: document.getElementById("inspector-status"),
  errorEl: document.getElementById("inspector-error"),
  list: document.getElementById("packet-list"),
  emptyEl: document.getElementById("packet-empty"),
  plumbingToggle: document.getElementById("inspector-plumbing"),
  backBtn: document.getElementById("inspector-back"),
  onClose: stopInspection,
});

document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && inspectedKey) stopInspection();
});

function updateCount() {
  countEl.textContent = String(topology.count());
}

function handleEventMessage(message) {
  if (message.type === "snapshot") {
    topology.reconcile(message.containers || []);
    feed.replace(message.events || []);
    updateCount();
    return;
  }
  if (message.type === "container_create") {
    topology.upsert(message.container, { animate: true });
    updateCount();
    return;
  }
  if (message.type === "container_delete") {
    topology.remove(message.container.id, { animate: true });
    updateCount();
    return;
  }
  if (message.type === "ebpf") {
    feed.add(message);
    // create/delete comets are driven by container_create / container_delete
    if (message.category !== "create" && message.category !== "delete") {
      topology.pulse(message.category, message.container_id);
    }
  }
}

function handleTrafficMessage(message) {
  if (message.type === "snapshot") {
    topology.resetLinks();
    for (const link of message.links || []) topology.onConnect(link);
    return;
  }
  if (message.type === "connect") topology.onConnect(message);
  else if (message.type === "packet") topology.onPacket(message);
  else if (message.type === "disconnect") topology.onDisconnect(message);
}

connectSocket("/events", {
  onStatus: (up) => setSocketState("events", up),
  onMessage: handleEventMessage,
});

connectSocket("/traffic", {
  onStatus: (up) => setSocketState("traffic", up),
  onMessage: handleTrafficMessage,
});

createBtn.addEventListener("click", async () => {
  createBtn.disabled = true;
  notice("");
  const result = await createContainer(templateSelect.value);
  createBtn.disabled = false;
  if (!result.ok) notice(result.payload?.error || "create failed");
});

destroyBtn.addEventListener("click", async () => {
  const container = topology.selectedContainer();
  if (!container) return;
  destroyBtn.disabled = true;
  const result = await destroyContainer(container.id);
  if (!result.ok && result.status !== 404) notice(result.payload?.error || "delete failed");
});

resetBtn.addEventListener("click", async () => {
  resetBtn.disabled = true;
  const result = await resetDemo();
  resetBtn.disabled = false;
  if (!result.ok) notice(result.payload?.error || "reset failed");
});
