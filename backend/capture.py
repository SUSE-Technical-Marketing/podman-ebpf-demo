"""On-demand packet capture using Inspektor Gadget's tcpdump gadget."""
import asyncio
import contextlib
import ipaddress
import json
import socket
import struct
import sys
import time
from dataclasses import dataclass

from .ig_tracer import LINE_LIMIT, gadget_tag
from .state import INTERNET

SNAPLEN = 1024
MAX_PAYLOAD = 512
STOP_TIMEOUT = 3.0
QUEUE_SIZE = 200
TCP_FLAGS = (
    (0x02, "S"), (0x01, "F"), (0x04, "R"),
    (0x08, "P"), (0x20, "U"), (0x10, "."),
)


class CaptureError(Exception):
    """Client-facing validation failure before starting a capture."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class CaptureTarget:
    src_name: str
    dst_name: str
    port: int
    container_name: str
    pf: str
    watched_ids: frozenset[str]


class CaptureSession:
    def __init__(self, target: CaptureTarget, proc, queue: asyncio.Queue):
        self.target = target
        self.proc = proc
        self.queue = queue
        self.task: asyncio.Task | None = None
        self.stopping = False


def _is_ipv4(addr: str) -> bool:
    try:
        return ipaddress.ip_address(addr).version == 4
    except ValueError:
        return False


def resolve_target(state, src: str, dst: str, raw_port: str) -> CaptureTarget:
    """Validate flow endpoints from State and build a safe --pf expression."""
    try:
        port = int(raw_port)
    except (TypeError, ValueError):
        raise CaptureError(400, "invalid port") from None
    if not 1 <= port <= 65535:
        raise CaptureError(400, "invalid port")
    if not src or not dst or src == dst:
        raise CaptureError(400, "invalid flow endpoints")
    if src == INTERNET and dst == INTERNET:
        raise CaptureError(400, "invalid flow endpoints")

    src_c = None if src == INTERNET else state.containers.get(src)
    dst_c = None if dst == INTERNET else state.containers.get(dst)
    if (src != INTERNET and (src_c is None or src_c.role == "internet")) or (
        dst != INTERNET and (dst_c is None or dst_c.role == "internet")
    ):
        raise CaptureError(404, "container not found")

    for container in (src_c, dst_c):
        if container is not None and not _is_ipv4(container.ip):
            raise CaptureError(400, f"{container.name} has no IPv4 address")

    # Attach to one concrete container's veth so each packet is captured once.
    attach = dst_c if dst_c is not None else src_c
    if src_c is not None and dst_c is not None:
        pf = f"ip host {src_c.ip} and ip host {dst_c.ip} and ip tcp port {port}"
    else:
        pf = f"ip host {attach.ip} and ip tcp port {port}"

    watched = frozenset(c.id for c in (src_c, dst_c) if c is not None)
    return CaptureTarget(
        src_name=state.name_of(src),
        dst_name=state.name_of(dst),
        port=port,
        container_name=attach.name,
        pf=pf,
        watched_ids=watched,
    )


def _format_payload(data: bytes) -> str:
    if not data:
        return ""
    chars = []
    # Strip CR before LF so HTTP/RESP lines render cleanly without doubled breaks.
    cleaned = data[:MAX_PAYLOAD].replace(b"\r\n", b"\n")
    for byte in cleaned:
        if 32 <= byte < 127 or byte in (9, 10):
            chars.append(chr(byte))
        else:
            chars.append(".")
    return "".join(chars)


def decode_packet(event: dict, state, port: int) -> dict | None:
    """Decode one ig tcpdump JSON event into headers and printable payload."""
    raw_hex = event.get("payload")
    if not isinstance(raw_hex, str) or not raw_hex:
        return None
    try:
        raw = bytes.fromhex(raw_hex)
    except ValueError:
        return None
    if len(raw) < 34:
        return None
    eth_type = struct.unpack("!H", raw[12:14])[0]
    if eth_type != 0x0800:
        return None
    if (raw[14] >> 4) != 4:
        return None
    ihl = (raw[14] & 0x0F) * 4
    total_len = struct.unpack("!H", raw[16:18])[0]
    ttl = raw[22]
    proto = raw[23]
    if ihl < 20 or proto != 6 or total_len < ihl + 20:
        return None

    # Respect IPv4 total_len so Ethernet trailing zero-padding is excluded.
    ip_end = min(len(raw), 14 + total_len)
    tcp_off = 14 + ihl
    if tcp_off + 20 > ip_end:
        return None
    sport, dport, seq, ack, off_flags, win = struct.unpack(
        "!HHIIHH", raw[tcp_off:tcp_off + 16])
    data_off = ((off_flags >> 12) & 0xF) * 4
    if data_off < 20 or tcp_off + data_off > ip_end:
        return None

    flag_bits = off_flags & 0x3F
    flags = "".join(ch for bit, ch in TCP_FLAGS if flag_bits & bit) or "."
    body = raw[tcp_off + data_off:ip_end]
    payload_len = max(len(body), total_len - ihl - data_off)

    src_ip = socket.inet_ntoa(raw[26:30])
    dst_ip = socket.inet_ntoa(raw[30:34])
    src_node = state.classify(src_ip)
    dst_node = state.classify(dst_ip)
    raw_ts = event.get("timestamp_raw")
    return {
        "type": "packet",
        "ts": raw_ts / 1e9 if raw_ts else time.time(),
        "src_ip": src_ip,
        "src_port": sport,
        "dst_ip": dst_ip,
        "dst_port": dport,
        "src_name": state.name_of(src_node) if src_node else src_ip,
        "dst_name": state.name_of(dst_node) if dst_node else dst_ip,
        "direction": "c2s" if dport == port else "s2c",
        "flags": flags,
        "ttl": ttl,
        "win": win,
        "seq": seq,
        "ack": ack,
        "size": int(event.get("packet_size") or len(raw)),
        "payload_len": payload_len,
        "payload": _format_payload(body),
    }


def _enqueue(queue: asyncio.Queue, item):
    if queue.full():
        with contextlib.suppress(asyncio.QueueEmpty):
            queue.get_nowait()
    queue.put_nowait(item)


class CaptureManager:
    """Runs at most one non-fatal ig tcpdump subprocess at a time."""

    def __init__(self, settings, state):
        self.settings = settings
        self.state = state
        self._lock = asyncio.Lock()
        self._active: CaptureSession | None = None
        self._tag: str | None = None

    async def start(self, target: CaptureTarget) -> CaptureSession:
        async with self._lock:
            if self._active is not None:
                await self._stop_locked(self._active, reason="replaced")
            if self._tag is None:
                self._tag = await gadget_tag()
            args = [
                "ig", "run",
                f"ghcr.io/inspektor-gadget/gadget/tcpdump:{self._tag}",
                "--runtimes", "podman",
                "--podman-socketpath", self.settings.podman_socket,
                "--pull=never", "--verify-image=false",
                "--containername", target.container_name,
                "--pf", target.pf,
                "--snaplen", str(SNAPLEN),
                "-o", "json",
            ]
            proc = await asyncio.create_subprocess_exec(
                *args, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE, limit=LINE_LIMIT,
            )
            session = CaptureSession(target, proc,
                                     asyncio.Queue(maxsize=QUEUE_SIZE))
            session.task = asyncio.create_task(self._read_loop(session))
            self._active = session
            return session

    async def stop(self, session: CaptureSession | None = None,
                   reason: str | None = None):
        async with self._lock:
            target = self._active if session is None else session
            if target is None or self._active is not target:
                return
            await self._stop_locked(target, reason=reason)

    async def stop_for_containers(self, deleted_ids: set[str]):
        if not deleted_ids:
            return
        async with self._lock:
            if (self._active is not None
                    and self._active.target.watched_ids & deleted_ids):
                await self._stop_locked(self._active,
                                        reason="container_deleted")

    async def _stop_locked(self, session: CaptureSession,
                           reason: str | None = None):
        session.stopping = True
        self._active = None
        await _terminate(session.proc)
        if session.task is not None and not session.task.done():
            session.task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await session.task
        if reason:
            _enqueue(session.queue, {"type": "ended", "reason": reason})
        _enqueue(session.queue, None)

    async def _read_loop(self, session: CaptureSession):
        drain = asyncio.create_task(_drain_stderr(session.proc.stderr))
        lines = 0
        try:
            while True:
                line = await session.proc.stdout.readline()
                if not line:
                    break
                text = line.decode(errors="replace").strip()
                if not text:
                    continue
                try:
                    event = json.loads(text)
                except ValueError:
                    continue
                packet = decode_packet(event, self.state, session.target.port)
                if packet is not None:
                    _enqueue(session.queue, packet)
                lines += 1
                if lines % 64 == 0:
                    await asyncio.sleep(0)
            rc = await session.proc.wait()
            if not session.stopping:
                if self._active is session:
                    self._active = None
                _enqueue(session.queue, {
                    "type": "error", "error": f"capture exited ({rc})",
                })
                _enqueue(session.queue, None)
        finally:
            drain.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await drain


async def _terminate(proc):
    """SIGTERM first so ig's tchandler detaches its TC BPF filter cleanly."""
    if proc.returncode is not None:
        return
    with contextlib.suppress(ProcessLookupError):
        proc.terminate()
    try:
        await asyncio.wait_for(proc.wait(), timeout=STOP_TIMEOUT)
    except asyncio.TimeoutError:
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        await proc.wait()


async def _drain_stderr(stream):
    while True:
        line = await stream.readline()
        if not line:
            return
        print(f"ig[tcpdump] {line.decode(errors='replace').rstrip()}",
              file=sys.stderr)
