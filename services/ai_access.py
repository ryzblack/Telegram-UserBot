"""Owner commands and scheduling for the optional Gemini guest mode."""

import asyncio
import logging
import re
from contextlib import suppress
from dataclasses import dataclass
from html import escape
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from services.ai_guests import nickname
from services.antigravity import AIError

ADMIN = {"guests", "users", "logs", "allow", "deny", "mute", "unmute", "cooldown", "user", "limit"}
logger = logging.getLogger(__name__)
admission = asyncio.Lock()
jobs = {}
timers = set()


@dataclass
class Job:
    chat: int
    task: asyncio.Task
    running: bool = False


def cancel_jobs(chat=None, uid=None):
    for user, job in list(jobs.items()):
        if (chat is None or chat == job.chat) and (uid is None or uid == user):
            job.task.cancel()


def number(value):
    if not re.fullmatch(r"[0-9]{1,8}", value):
        raise AIError("Укажите целое число от 0 до 99999999.")
    return int(value)


async def target_user(client, msg, target):
    if not target:
        user = getattr(msg.reply_to_message, "from_user", None)
        if not user:
            raise AIError("Ответьте на сообщение человека или укажите @username либо Telegram ID.")
    elif re.fullmatch(r"[1-9][0-9]{0,17}", target):
        return int(target), target
    elif re.fullmatch(r"@[a-zA-Z0-9_]+", target):
        try:
            user = await client.get_users(target)
        except Exception:
            raise AIError("Пользователь не найден.") from None
    else:
        raise AIError("Укажите @username или Telegram ID.")
    if not user or getattr(user, "is_bot", False) or getattr(user, "is_deleted", False):
        raise AIError("Нужен действующий аккаунт пользователя.")
    return user.id, nickname(user)


async def edit_service(memory, msg, text, **kwargs):
    await msg.edit(text, **kwargs)
    await asyncio.to_thread(memory.mark, msg.chat.id, msg.id, "service")


async def admin(client, msg, action, value, store, preference):
    chat = msg.chat.id
    if action in ("allow", "deny") and value.strip().casefold() == "all":
        enabled = action == "allow"
        async with admission:
            revoked = await store.call(store.allow_all, chat, enabled, tuple(jobs))
            for uid in revoked:
                cancel_jobs(uid=uid)
        text = ("✅ Доступ открыт всем во всех чатах с разрешённым гостевым режимом. "
                "Личные запреты сохранены. Чтобы вернуться к белому списку, отправьте .ai deny all."
                if enabled else "✅ Общий доступ закрыт. Сохранён белый список.")
        await edit_service(store.memory, msg, text)
        return
    if action in ("users", "logs") or (action == "guests" and value == "stats"):
        if action == "logs" and chat != client.me.id:
            raise AIError("Журнал доступен только в Избранном.")
        report = await store.call(store.report, chat, "stats" if action == "guests" else action)
        for i in range(0, len(report), 2000):
            if i:
                sent = await client.send_message(chat, escape(report[i:i+2000]), message_thread_id=msg.message_thread_id)
                await asyncio.to_thread(store.memory.mark, chat, sent.id, "service")
            else:
                await edit_service(store.memory, msg, escape(report[:2000]))
        return
    if action == "guests":
        cmd, _, arg = value.partition(" ")
        if cmd in ("on", "off"):
            key, setting = "guests", cmd == "on"
        elif cmd in ("disable", "enable"):
            key, setting = "blocked", cmd == "disable"
        elif cmd == "limit":
            key, setting = "guest_limit", number(arg)
        elif cmd == "timezone":
            try:
                ZoneInfo(arg)
            except (ZoneInfoNotFoundError, ValueError):
                raise AIError("Укажите часовой пояс, например Europe/Moscow.") from None
            key, setting = "guest_timezone", arg
        elif cmd in ("model", "mode"):
            key = "guest_" + cmd
            setting = "" if cmd == "model" and arg == "inherit" else preference(cmd, arg)
        else:
            raise AIError(".ai guests on/off, enable/disable, stats, limit, timezone, model, mode")
        async with admission:
            await store.call(store.configure, chat, key, setting)
            if cmd in ("off", "disable"):
                cancel_jobs(chat if cmd == "disable" else None)
        await edit_service(store.memory, msg, "✅ " + escape(await store.call(store.report, chat, "guests")))
        return

    parts = value.split()
    param = None
    if action in ("limit", "cooldown", "mute"):
        param = parts.pop() if parts else ""
        if action == "mute":
            match = re.fullmatch(r"([1-9][0-9]{0,4})([mhd])", param)
            if not match:
                raise AIError("Формат: .ai mute @username 30m, 2h или 1d")
            param = int(match[1]) * {"m": 60, "h": 3600, "d": 86400}[match[2]]
        elif action != "limit" or param != "reset":
            param = number(param)
    if action == "unmute":
        param = 0
    uid, name = await target_user(client, msg, " ".join(parts))
    if uid == client.me.id:
        raise AIError("Владелец уже имеет полный доступ.")
    async with admission:
        result = await store.call(store.manage, action, uid, name, param)
        if action in ("deny", "mute"):
            cancel_jobs(uid=uid)
    await edit_service(store.memory, msg, escape(result))


async def notice(client, msg, text, memory):
    sent = await client.send_message(msg.chat.id, escape(text), reply_to_message_id=msg.id,
                                     message_thread_id=msg.message_thread_id, disable_notification=True)
    await asyncio.to_thread(memory.mark, msg.chat.id, sent.id, "service")
    expire_notice(memory, sent)


def expire_notice(memory, sent):
    async def remove():
        await asyncio.sleep(10)
        with suppress(Exception):
            await sent.delete()
            await asyncio.to_thread(memory.unmark_messages, sent.chat.id, [sent.id])

    timer = asyncio.create_task(remove())
    timers.add(timer)
    timer.add_done_callback(timers.discard)


async def submit(client, msg, store, gate, generate, reason, me):
    uid, chat = msg.from_user.id, msg.chat.id
    async with admission:
        if uid in jobs:
            reason = "⏳ Предыдущий запрос ещё обрабатывается."
        elif sum(job.chat == chat and not job.running for job in jobs.values()) >= 3:
            reason = "⏳ Очередь заполнена."
        decision, detail = await store.call(store.authorize, msg, "me" if me else "admit", len(jobs), reason)
        if decision == "ok":
            task = asyncio.create_task(worker(client, msg, store, gate, generate))
            jobs[uid] = Job(chat, task)
            task.add_done_callback(lambda done: finished(uid, done))
            return
    if decision == "spam":
        title = getattr(msg.chat, "title", None) or "ЛС"
        sent = await client.send_message("me", escape(
            f"🛡 Защита Gemini\n{nickname(msg.from_user)} · {title}\nСпам запросами. Блокировка на 15 минут."))
        await asyncio.to_thread(store.memory.mark, client.me.id, sent.id, "service")
    elif decision in ("reject", "me"):
        await notice(client, msg, detail if me else f"👤 {nickname(msg.from_user)} · {detail}", store.memory)


def finished(uid, task):
    if jobs.get(uid) and jobs[uid].task is task:
        del jobs[uid]
    if not task.cancelled() and task.exception():
        logger.error("Guest worker failed (%s)", type(task.exception()).__name__)


async def worker(client, msg, store, gate, generate):
    uid, chat = msg.from_user.id, msg.chat.id
    progress = None
    status, tokens = "cancelled", 0

    async def verify():
        decision, _ = await store.call(store.authorize, msg, "verify")
        if decision != "ok":
            raise asyncio.CancelledError

    try:
        async with gate.turn(guest=True):
            jobs[uid].running = True
            await verify()
            progress = await client.send_message(
                msg.chat.id, '<emoji id="5424833450521701096">✨</emoji> <i>Думаю…</i>',
                reply_to_message_id=msg.id, message_thread_id=msg.message_thread_id,
            )
            await asyncio.to_thread(store.memory.mark, chat, progress.id, "service")
            tokens = await generate(progress, verify)
            status = "ok"
    except asyncio.CancelledError:
        if progress:
            with suppress(Exception):
                await progress.delete()
                await asyncio.to_thread(store.memory.unmark_messages, chat, [progress.id])
        raise
    except Exception as exc:
        status = "error"
        logger.warning("Guest turn failed (%s)", type(exc).__name__)
        if progress:
            with suppress(Exception):
                await progress.delete()
                await asyncio.to_thread(store.memory.unmark_messages, chat, [progress.id])
        await notice(client, msg, "❌ Не удалось обработать запрос. Попробуйте позже.", store.memory)
    finally:
        await store.call(store.log, msg, status, tokens)
