"""Owner-only rendering through the Compose Playwright MCP worker."""
import asyncio
from pathlib import Path

import aiohttp
from aiohttp import web

from services.ai_links import checked_url, public_socket
from services.antigravity import AIError

BROWSER = Path("/browser")
lock = asyncio.Lock()


async def render(target, session):
    remaining = 15 * 1024**2
    requests = 80
    loaded = False

    async def resource(request):
        nonlocal remaining, requests, loaded
        requests -= 1
        kind = request.query.get("kind")
        try:
            url = checked_url(request.query["url"])
            if requests < 0 or remaining <= 0 or target.origin() != url.origin():
                raise web.HTTPForbidden()
            if kind == "document":
                if url != target.with_fragment(None) or loaded:
                    raise web.HTTPForbidden()
            elif kind not in ("image", "stylesheet", "script", "font"):
                raise web.HTTPForbidden()
            async with session.get(url, allow_redirects=False) as response:
                if response.status != 200 or response.headers.get("Content-Encoding", "identity") != "identity":
                    raise web.HTTPBadGateway()
                if kind == "document" and response.content_type not in (
                    "text/html", "text/plain", "image/png", "image/jpeg", "image/webp"
                ):
                    raise web.HTTPUnsupportedMediaType()
                body = bytearray()
                async for part in response.content.iter_chunked(16384):
                    remaining -= len(part)
                    if remaining < 0 or len(body) + len(part) > 4 * 1024**2:
                        raise web.HTTPBadGateway()
                    body.extend(part)
                if kind == "document":
                    loaded = True
                return web.Response(body=bytes(body), headers={"Content-Type": response.headers["Content-Type"]})
        except (KeyError, ValueError, OSError, aiohttp.ClientError, asyncio.TimeoutError):
            raise web.HTTPBadGateway() from None

    app = web.Application()
    app.router.add_get("/", resource)
    runner = web.AppRunner(app, access_log=None, shutdown_timeout=1)
    await runner.setup()
    path = BROWSER / "resource.sock"
    try:
        await web.UnixSite(runner, str(path)).start()
        path.chmod(0o660)
        reader, writer = await asyncio.open_unix_connection(BROWSER / "screenshot.sock")
        try:
            writer.write(str(target).encode() + b"\n")
            await writer.drain()
            data = bytearray()
            while part := await reader.read(65536):
                data.extend(part)
                if len(data) > 5 * 1024**2:
                    raise ValueError()
            if not loaded or not data.startswith(b"\xff\xd8") or not data.endswith(b"\xff\xd9"):
                raise ValueError()
            return data
        finally:
            writer.close()
    finally:
        await runner.cleanup()
        path.unlink(missing_ok=True)


async def screenshot(url):
    if not (BROWSER / "screenshot.sock").is_socket():
        raise AIError("Сервис скриншотов недоступен. Запустите playwright в Docker Compose.")
    if lock.locked():
        raise AIError("Браузер занят. Повторите запрос через несколько секунд.")
    async with lock:
        try:
            target = checked_url(url)
            connector = aiohttp.TCPConnector(socket_factory=public_socket, limit=8)
            async with aiohttp.ClientSession(
                connector=connector, cookie_jar=aiohttp.DummyCookieJar(), auto_decompress=False,
                timeout=aiohttp.ClientTimeout(total=10), headers={"Accept-Encoding": "identity"},
            ) as session:
                return await asyncio.wait_for(render(target, session), 35)
        except (ValueError, OSError, asyncio.TimeoutError, aiohttp.ClientError):
            raise AIError("Не удалось сделать скриншот. Пришлите прямую публичную ссылку без перенаправлений.") from None
