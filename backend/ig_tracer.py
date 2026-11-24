"""The four ig gadget runners. Any unexpected exit is fatal on purpose."""
import asyncio
import re
import sys

GADGETS = ("trace_tcp", "top_tcp", "trace_open", "trace_exec")
VERSION_RE = re.compile(r"v\d+\.\d+\.\d+")
LINE_LIMIT = 1 << 20  # top_tcp frames outgrow asyncio's 64 KiB default


async def gadget_tag() -> str:
    proc = await asyncio.create_subprocess_exec(
        "ig", "version", stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL)
    out, _ = await proc.communicate()
    match = VERSION_RE.search(out.decode(errors="replace"))
    if not match:
        raise RuntimeError("cannot determine the installed ig version")
    return match.group(0)


class IgTracer:
    def __init__(self, settings, ingest):
        self.settings = settings
        self.ingest = ingest

    async def run(self):
        tag = await gadget_tag()
        common = ("--runtimes", "podman",
                  "--podman-socketpath", self.settings.podman_socket,
                  "--pull=never", "--verify-image=false", "-o", "json")
        await asyncio.gather(*(
            self._supervise(gadget, tag, common) for gadget in GADGETS
        ))

    async def _supervise(self, gadget: str, tag: str, common: tuple):
        args = ["ig", "run", f"ghcr.io/inspektor-gadget/gadget/{gadget}:{tag}"]
        if gadget == "top_tcp":
            args += ["--map-fetch-interval", "1000ms"]
        elif gadget == "trace_open":
            args += ["--filter", "fname~^/tmp/jobs/"]
        args += [*common]
        proc = await asyncio.create_subprocess_exec(
            *args, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE, limit=LINE_LIMIT)
        drain = asyncio.create_task(self._drain(gadget, proc.stderr))
        lines = 0
        try:
            while True:
                line = await proc.stdout.readline()
                if not line:
                    raise RuntimeError(
                        f"ig {gadget} exited with {await proc.wait()}")
                await self.ingest(gadget, line.decode(errors="replace"))
                lines += 1
                if lines % 64 == 0:
                    await asyncio.sleep(0)
        finally:
            drain.cancel()
            if proc.returncode is None:
                proc.kill()
            await proc.wait()

    async def _drain(self, gadget: str, stream):
        while True:
            line = await stream.readline()
            if not line:
                return
            print(f"ig[{gadget}] {line.decode(errors='replace').rstrip()}",
                  file=sys.stderr)
