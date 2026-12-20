"""Async agy adapter. In Compose only the companion runs CLI processes."""

import asyncio
import json
import logging
import os
import re
import shutil
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

EXCHANGE = os.getenv("ANTIGRAVITY_DIR")
SOCKET = Path(EXCHANGE or "/exchange") / "agy.sock"
HOME = Path.home() if __name__ == "__main__" else Path.home() / ".local/share/telegram-userbot"
PIPE = asyncio.subprocess.PIPE
TIMEOUT = 300
logger = logging.getLogger(__name__)


class AIError(Exception):
    """Only these messages may be displayed in Telegram."""


async def stop(process):
    if process.returncode is None:
        try:
            process.kill()
        except ProcessLookupError:
            pass
    await process.wait()


async def spawn(*args, cwd=None):
    HOME.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        return await asyncio.create_subprocess_exec(
            "agy", *args, cwd=cwd or HOME, env={"PATH": os.environ["PATH"], "HOME": str(HOME)},
            stdin=PIPE, stdout=PIPE, stderr=asyncio.subprocess.DEVNULL,
        )
    except FileNotFoundError:
        raise AIError("Установите Antigravity CLI (agy) или запустите Docker Compose.") from None


async def run(*args, data=b"", cwd=None, timeout=20):
    process = await spawn(*args, cwd=cwd)
    try:
        stdout, _ = await asyncio.wait_for(process.communicate(data), timeout)
        return process.returncode, stdout.decode(errors="replace").strip()
    finally:
        await stop(process)


def callback_value(value):
    value = value.strip()
    if not value or len(value) > 4096 or any(c.isspace() for c in value):
        raise AIError("Укажите код или полный URL в .ai callback")
    if value.startswith(("localhost:", "127.0.0.1:")):
        value = "http://" + value
    if re.fullmatch(r"[a-zA-Z0-9._~+/%=-]+", value):
        return value
    try:
        url = urlsplit(value)
        if ((url.scheme == "http" and url.hostname in ("localhost", "127.0.0.1", "::1"))
                or (url.scheme == "https" and url.hostname == "antigravity.google")):
            if parse_qs(url.query).get("code"):
                return value
    except ValueError:
        pass
    raise AIError("Нужен код авторизации или полный URL с параметром code.")


class Login:
    def __init__(self):
        self.process = None
        self.timer = None
        self.lock = asyncio.Lock()

    def expire(self):
        process, self.process = self.process, None
        if process and process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass

    async def cancel(self):
        if self.process:
            self.timer.cancel()
            process, self.process = self.process, None
            await stop(process)

    async def start(self):
        async with self.lock:
            await self.cancel()
            process = await spawn("login", "--no-browser")
            try:
                while line := await asyncio.wait_for(process.stdout.readline(), 15):
                    url = line.decode(errors="replace").strip()
                    if url.startswith("https://accounts.google.com/"):
                        self.process = process
                        self.timer = asyncio.get_running_loop().call_later(600, self.expire)
                        return url
                raise AIError("Не удалось получить ссылку Google. Проверьте .ai settings")
            finally:
                if self.process is not process:
                    await stop(process)

    async def finish(self, value):
        value = callback_value(value)
        async with self.lock:
            if not self.process or self.process.returncode is not None:
                raise AIError("Нет активного входа. Запустите .ai auth заново.")
            self.timer.cancel()
            try:
                await asyncio.wait_for(self.process.communicate((value + "\n").encode()), 45)
                if self.process.returncode:
                    raise AIError("Google не подтвердил вход. Повторите .ai auth")
                return "✅ Вход в Antigravity выполнен."
            finally:
                await self.cancel()


login = Login()


def collect_image(work, conversation):
    # Never open an arbitrary filename or URL from model output.
    if not re.fullmatch(r"[a-fA-F0-9-]{36}", conversation):
        raise AIError("CLI не вернул идентификатор изображения.")
    brain = HOME / ".gemini/antigravity-cli/brain" / conversation
    for folder in (brain, work):
        if not folder.is_dir() or folder.is_symlink():
            continue
        for path in folder.iterdir():
            if path.stem == "input" or path.suffix.lower() not in (".png", ".jpeg", ".jpg"):
                continue
            if path.is_symlink() or not path.is_file() or path.stat().st_size > 10 * 1024**2:
                continue
            if folder == brain:
                name = "output" + path.suffix.lower()
                with path.open("rb") as source, (work / name).open("xb") as target:
                    shutil.copyfileobj(source, target)
                path.unlink()
                return name
            return path.name
    raise AIError("CLI не создал фото. Проверьте поддержку генерации и квоту модели.")


async def chat(work, prompt, model, image, effort="medium"):
    work = Path(work)
    deny = ["command(*)", "write_file(*)", "mcp(*)", "read_url(*)", "execute_url(*)",
            f"read_file({HOME})", f"read_file({Path.cwd()})"]
    inputs = [f"read_file({path})" for path in work.glob("input.*")]
    if not inputs:
        deny.append("read_file(*)")
    settings = {
        "permissions": {"deny": deny, "allow": inputs},
        "allowNonWorkspaceAccess": False,
        "toolPermission": "strict",
    }
    args = ["--effort", effort, "--no-server", "--disable-slash-commands", "--settings", json.dumps(settings),
            "--input-format", "stream-json", "--output-format", "stream-json"]
    if model != "auto":
        args.extend(["--model", model])
    # NDJSON on stdin also works for histories larger than the OS argv limit.
    event = {"event": "user", "message": {"content": prompt}}
    code, stdout = await run(*args, cwd=work, data=(json.dumps(event) + "\n").encode(), timeout=TIMEOUT)
    result = {}
    for line in stdout.split("\n"):
        if not line:
            continue
        obj = json.loads(line)
        if obj.get("event") == "init":
            model = obj["init"].get("model") or model
        if obj.get("event") == "result":
            result = obj["result"]
    if code or result.get("status") != "SUCCESS":
        if "authenticat" in result.get("error", "").lower():
            raise AIError("Требуется вход. Выполните .ai auth в Избранном.")
        raise AIError("Ошибка Antigravity. Проверьте модель, вход и квоту в .ai settings")
    if image:
        return await asyncio.to_thread(collect_image, work, result.get("conversation_id", ""))
    answer = result.get("response", "").strip()
    if not answer:
        raise AIError("Antigravity вернул пустой ответ.")
    return {"text": answer, "model": result.get("model") or model,
            "tokens": result.get("usage", {}).get("total_tokens")}


async def dispatch(action, **params):
    if action == "auth":
        return await login.start()
    if action == "callback":
        return await login.finish(params["value"])
    if action == "status":
        code, _ = await run("login", "--status")
        if code == 1:
            return {"authenticated": False, "models": ""}
        if code:
            raise AIError("Не удалось проверить вход.")
        code, models = await run("models")
        return {"authenticated": True, "models": models if not code else ""}
    if action == "chat":
        return await chat(**params)
    raise AIError("Неизвестная команда Antigravity.")


async def handle(reader, writer):
    try:
        try:
            request = json.loads(await asyncio.wait_for(reader.readline(), 10))
            if request["action"] == "chat":
                work = Path(request["work"])
                if work.parent != SOCKET.parent or not work.name.startswith("ai-") or work.is_symlink():
                    raise AIError("Недопустимый каталог.")
                request["work"] = work
            response = {"result": await dispatch(**request)}
        except AIError as exc:
            response = {"error": str(exc)}
        except asyncio.TimeoutError:
            response = {"error": "Antigravity не ответил вовремя."}
        except Exception as exc:
            logger.error("Antigravity request failed (%s)", type(exc).__name__)
            response = {"error": "Ошибка связи с Antigravity CLI."}
        writer.write(json.dumps(response, ensure_ascii=False).encode() + b"\n")
        await writer.drain()
    finally:
        writer.close()
        await writer.wait_closed()


async def request(action, **params):
    if not EXCHANGE:
        return await dispatch(action, **params)
    try:
        reader, writer = await asyncio.open_unix_connection(SOCKET, limit=4 * 1024**2)
    except OSError:
        raise AIError("Сервис Antigravity недоступен. Проверьте docker compose ps.") from None
    try:
        payload = json.dumps(dict(action=action, **params), ensure_ascii=False)
        writer.write(payload.encode() + b"\n")
        await writer.drain()
        response = json.loads(await asyncio.wait_for(reader.readline(), TIMEOUT + 10))
        if "error" in response:
            raise AIError(response["error"])
        return response["result"]
    finally:
        writer.close()
        await writer.wait_closed()


async def serve():
    server = await asyncio.start_unix_server(handle, SOCKET, limit=4 * 1024**2)
    SOCKET.chmod(0o600)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(serve())
