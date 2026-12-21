"""Network-isolated Playwright MCP worker. One disposable browser per screenshot."""
import asyncio
import json
import os
import signal
import tempfile
from pathlib import Path

SOCKET = Path("/browser/screenshot.sock")


async def capture(url, directory):
    proc = await asyncio.create_subprocess_exec(
        "playwright-mcp", "--isolated", "--headless", "--no-sandbox",
        "--executable-path", "/usr/bin/chromium", "--viewport-size", "1440x960",
        "--snapshot-mode", "none", "--image-responses", "omit",
        "--output-dir", directory, "--init-page", "/opt/browser-init.js",
        cwd=directory, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL, start_new_session=True, limit=2**20,
    )

    async def rpc(method, params, number=None):
        data = {"jsonrpc": "2.0", "method": method, "params": params}
        if number:
            data["id"] = number
        proc.stdin.write(json.dumps(data).encode() + b"\n")
        await proc.stdin.drain()
        while number:
            reply = json.loads(await proc.stdout.readline())
            if reply.get("id") != number:
                continue
            if "error" in reply or reply["result"].get("isError"):
                raise RuntimeError(method)
            return

    try:
        await rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                 "clientInfo": {"name": "userbot", "version": "1"}}, 1)
        await rpc("notifications/initialized", {})
        await rpc("tools/call", {"name": "browser_navigate", "arguments": {"url": url}}, 2)
        await rpc("tools/call", {"name": "browser_take_screenshot",
                                 "arguments": {"type": "jpeg", "filename": "shot.jpg"}}, 3)
        photo = Path(directory) / "shot.jpg"
        if photo.is_symlink() or photo.stat().st_size > 5 * 1024**2:
            raise ValueError()
        return photo.read_bytes()
    finally:
        proc.stdin.close()
        try:
            await asyncio.wait_for(proc.wait(), 2)
        except asyncio.TimeoutError:
            os.killpg(proc.pid, signal.SIGKILL)
            await proc.wait()


async def handle(reader, writer):
    try:
        url = (await asyncio.wait_for(reader.readline(), 3)).decode().strip()
        if url.startswith(("https://", "http://")):
            with tempfile.TemporaryDirectory() as directory:
                writer.write(await asyncio.wait_for(capture(url, directory), 30))
                await writer.drain()
    except Exception as exc:
        print("Screenshot failed", type(exc).__name__, flush=True)
    finally:
        writer.close()


async def main():
    SOCKET.unlink(missing_ok=True)
    server = await asyncio.start_unix_server(handle, SOCKET)
    SOCKET.chmod(0o660)
    await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
