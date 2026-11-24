// WebSocket reconnect and the three mutating API calls.

export function connectSocket(path, handlers) {
  let socket = null;
  let attempt = 0;
  let timer = null;
  let stopped = false;

  const schedule = () => {
    if (stopped) return;
    const delay = Math.min(500 * 2 ** attempt, 5000);
    attempt += 1;
    timer = setTimeout(open, delay);
  };

  const open = () => {
    const scheme = location.protocol === "https:" ? "wss" : "ws";
    socket = new WebSocket(scheme + "://" + location.host + path);
    socket.onopen = () => {
      attempt = 0;
      handlers.onStatus?.(true);
    };
    socket.onmessage = (event) => {
      try {
        handlers.onMessage(JSON.parse(event.data));
      } catch (err) {
        console.warn("bad message", err);
      }
    };
    socket.onclose = () => {
      handlers.onStatus?.(false);
      schedule();
    };
    socket.onerror = () => socket.close();
  };

  open();
  return {
    close() {
      stopped = true;
      clearTimeout(timer);
      socket?.close();
    },
  };
}

async function request(method, url, body) {
  const options = { method, headers: {} };
  if (body !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  const response = await fetch(url, options);
  const text = await response.text();
  let payload = null;
  try {
    payload = text ? JSON.parse(text) : null;
  } catch {
    payload = { error: text };
  }
  return { ok: response.ok, status: response.status, payload };
}

export const createContainer = (template) =>
  request("POST", "/container", { template });

export const destroyContainer = (id) =>
  request("DELETE", "/container/" + encodeURIComponent(id));

export const resetDemo = () => request("POST", "/reset");
