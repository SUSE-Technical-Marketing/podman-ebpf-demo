"""Live checks against a running demo. Runs inside the visualizer image."""
import asyncio
import json
import sys

import aiohttp

URL = "http://127.0.0.1:8080"
NEEDED = {"tcp", "openat", "exec"}
TIMEOUT = 90


async def telemetry():
    seen = set()
    traffic = False

    async def watch_events(ws):
        nonlocal seen
        async for message in ws:
            if message.type != aiohttp.WSMsgType.TEXT:
                continue
            data = json.loads(message.data)
            if data.get("type") == "ebpf":
                seen.add(data["category"])

    async def watch_traffic(ws):
        nonlocal traffic
        async for message in ws:
            if message.type != aiohttp.WSMsgType.TEXT:
                continue
            data = json.loads(message.data)
            if data.get("type") in ("connect", "packet"):
                traffic = True

    async with aiohttp.ClientSession() as session:
        events = await session.ws_connect(URL + "/events")
        packets = await session.ws_connect(URL + "/traffic")
        tasks = [asyncio.create_task(watch_events(events)),
                 asyncio.create_task(watch_traffic(packets))]
        loop = asyncio.get_running_loop()
        deadline = loop.time() + TIMEOUT
        while loop.time() < deadline:
            if NEEDED <= seen and traffic:
                for task in tasks:
                    task.cancel()
                await events.close()
                await packets.close()
                return True
            await asyncio.sleep(0.5)
        for task in tasks:
            task.cancel()
        print(f"missing telemetry: events={sorted(seen)} traffic={traffic}",
              file=sys.stderr)
        return False


async def create():
    async with aiohttp.ClientSession() as session:
        response = await session.post(URL + "/container",
                                      json={"template": "worker"})
        body = await response.text()
        print(response.status, body)
        return response.status == 201


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "telemetry"
    ok = asyncio.run(telemetry() if mode == "telemetry" else create())
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
