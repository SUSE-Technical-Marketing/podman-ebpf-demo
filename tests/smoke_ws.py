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
    closed = []

    async def watch_events(ws):
        nonlocal seen
        async for message in ws:
            if message.type != aiohttp.WSMsgType.TEXT:
                continue
            data = json.loads(message.data)
            if data.get("type") == "ebpf":
                seen.add(data["category"])
        closed.append(f"events({ws.close_code})")

    async def watch_traffic(ws):
        nonlocal traffic
        async for message in ws:
            if message.type != aiohttp.WSMsgType.TEXT:
                continue
            data = json.loads(message.data)
            if data.get("type") in ("connect", "packet"):
                traffic = True
        closed.append(f"traffic({ws.close_code})")

    async with aiohttp.ClientSession() as session:
        events = await session.ws_connect(URL + "/events")
        packets = await session.ws_connect(URL + "/traffic")
        tasks = [asyncio.create_task(watch_events(events)),
                 asyncio.create_task(watch_traffic(packets))]
        try:
            loop = asyncio.get_running_loop()
            deadline = loop.time() + TIMEOUT
            while loop.time() < deadline:
                if NEEDED <= seen and traffic:
                    return True
                if closed:
                    print(f"ws closed early: {closed} events={sorted(seen)} "
                          f"traffic={traffic}", file=sys.stderr)
                    return False
                await asyncio.sleep(0.5)
            print(f"missing telemetry: events={sorted(seen)} traffic={traffic}",
                  file=sys.stderr)
            return False
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await events.close()
            await packets.close()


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
