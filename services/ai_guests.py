"""Guest access, shared dialog membership and usage accounting in the AI database."""

import asyncio
import json
import math
import sqlite3
import time
from contextlib import asynccontextmanager, closing
from datetime import datetime, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

from services.antigravity import AIError


# Keep the original 0/1 values for explicit denials and invitations.
DENIED, INVITED, PUBLIC = 0, 1, 2


def nickname(user):
    if getattr(user, "username", None):
        return "@" + user.username
    return " ".join(filter(None, (getattr(user, "first_name", None),
                                  getattr(user, "last_name", None)))) or "Гость"


def day_bounds(zone, now):
    start = datetime.fromtimestamp(now, ZoneInfo(zone)).replace(hour=0, minute=0, second=0, microsecond=0)
    return start.timestamp(), (start + timedelta(days=1)).timestamp()


def duration(seconds):
    minutes = max(1, math.ceil(seconds / 60))
    return f"{minutes // 60} ч. {minutes % 60} мин."


class GuestStore:
    def __init__(self, memory):
        self.memory = memory

    def execute(self, method, *args):
        with closing(self.memory.connect()) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            cfg = self.memory.settings(db)
            return method(db, cfg, time.time(), *args)

    async def call(self, method, *args):
        return await asyncio.to_thread(self.execute, method, *args)

    @staticmethod
    def configure(db, cfg, now, chat, key, value):
        if key == "blocked":
            if value:
                db.execute("INSERT OR IGNORE INTO guest_blocks VALUES (?)", (chat,))
                db.execute("DELETE FROM shared_sessions WHERE chat=?", (chat,))
            else:
                db.execute("DELETE FROM guest_blocks WHERE chat=?", (chat,))
        else:
            if key == "guests" and not value:
                db.execute("INSERT OR REPLACE INTO preferences VALUES ('guest_allow_all','false')")
            if key == "guests" and cfg.guests != value:
                db.execute("DELETE FROM shared_sessions")
            db.execute("INSERT OR REPLACE INTO preferences VALUES (?,?)", (key, json.dumps(value)))

    def allow_all(self, db, cfg, now, chat, enabled, active):
        if enabled and not cfg.guests:
            self.configure(db, cfg, now, chat, "guests", True)
        self.configure(db, cfg, now, chat, "guest_allow_all", enabled)
        if not enabled:
            return [uid for uid in active if not db.execute(
                "SELECT 1 FROM guests WHERE uid=? AND allowed=?", (uid, INVITED)
            ).fetchone()]
        return []

    @staticmethod
    def participant(db, cfg, uid, name, create):
        row = db.execute("SELECT * FROM guests WHERE uid=?", (uid,)).fetchone()
        if row is None and cfg.guest_allow_all and create:
            db.execute("INSERT INTO guests(uid,name,allowed,cooldown) VALUES (?,?,?,0)", (uid, name, PUBLIC))
            row = db.execute("SELECT * FROM guests WHERE uid=?", (uid,)).fetchone()
        if row and (row["allowed"] == INVITED or (cfg.guest_allow_all and row["allowed"] == PUBLIC)):
            return row
        return None

    @staticmethod
    def blocked(db, cfg, now, chat):
        return bool(db.execute("SELECT 1 FROM guest_blocks WHERE chat=?", (chat,)).fetchone())

    @staticmethod
    def enabled(db, cfg, chat):
        return cfg.guests and not db.execute("SELECT 1 FROM guest_blocks WHERE chat=?", (chat,)).fetchone()

    @staticmethod
    def session(db, cfg, now, chat, target=None):
        row = db.execute("SELECT * FROM shared_sessions WHERE chat=?", (chat,)).fetchone()
        if not row:
            return None
        if cfg.pause and now - row["owner_at"] > cfg.pause * 3600:
            db.execute("DELETE FROM shared_sessions WHERE chat=?", (chat,))
            return None
        if target is not None and not db.execute(
            "SELECT 1 FROM shared_answers WHERE chat=? AND message=? AND session=?",
            (chat, target, row["session"]),
        ).fetchone():
            return None
        return row["session"]

    def owner_context(self, db, cfg, now, chat):
        return self.enabled(db, cfg, chat), self.session(db, cfg, now, chat)

    def publish(self, db, cfg, now, chat, ids, guest):
        if not self.enabled(db, cfg, chat):
            return
        if guest:
            session = self.session(db, cfg, now, chat, guest.reply_to_message_id)
            if not session:
                return
        else:
            session = self.session(db, cfg, now, chat) or uuid4().hex
            db.execute("""INSERT INTO shared_sessions VALUES (?,?,?) ON CONFLICT(chat)
                          DO UPDATE SET owner_at=excluded.owner_at""", (chat, session, now))
        db.executemany("INSERT OR REPLACE INTO shared_answers VALUES (?,?,?)",
                       [(chat, mid, session) for mid in ids])

    @staticmethod
    def usage(db, cfg, now, row):
        start, end = day_bounds(cfg.guest_timezone, now)
        used, total = db.execute(
            """SELECT COUNT(CASE WHEN uid=? AND stamp>=? THEN 1 END), COUNT(*)
               FROM guest_usage WHERE status='ok' AND stamp>=? AND stamp<?""",
            (row["uid"], row["reset"], start, end)).fetchone()
        return used, total, duration(end - now)

    def profile(self, db, cfg, now, row):
        used, _, left = self.usage(db, cfg, now, row)
        daily = row["daily"]
        remaining = max(0, daily - used) if daily else "∞"
        status = "🟢 Доступ разрешён" if row["muted"] <= now else "🔇 Блокировка ещё " + duration(row["muted"] - now)
        return (f"👤 {row['name']}\n{status}\n📊 Использовано: {used}/{daily or '∞'}"
                f"\n⚡ Осталось: {remaining}\n⏳ Интервал: {row['cooldown']} сек.\n🔄 Обновление через {left}")

    def manage(self, db, cfg, now, action, uid, name, value):
        if action == "allow":
            db.execute("""INSERT INTO guests(uid,name,cooldown) VALUES (?,?,0) ON CONFLICT(uid)
                          DO UPDATE SET allowed=1,name=excluded.name""", (uid, name))
        row = self.participant(db, cfg, uid, name, create=True)
        if not row:
            raise AIError("Пользователь не в белом списке.")
        if action == "user":
            return self.profile(db, cfg, now, row)
        if action == "deny":
            db.execute("UPDATE guests SET allowed=0 WHERE uid=?", (uid,))
        if action in ("mute", "unmute"):
            db.execute("UPDATE guests SET muted=?, strikes='[]' WHERE uid=?", (now + value, uid))
        if action == "cooldown":
            db.execute("UPDATE guests SET cooldown=? WHERE uid=?", (value, uid))
        if action == "limit":
            if value == "reset":
                db.execute("UPDATE guests SET reset=? WHERE uid=?", (now, uid))
            else:
                db.execute("UPDATE guests SET daily=? WHERE uid=?", (value, uid))
        return f"✅ {row['name']} · {action} {value if value is not None else ''}".strip()

    def authorize(self, db, cfg, now, msg, check, reserved=0, reason=""):
        """Return (decision, detail). Only the admission pass updates cooldown and spam."""
        uid, chat = msg.from_user.id, msg.chat.id
        if not self.enabled(db, cfg, chat):
            return "ignore", ""
        name = nickname(msg.from_user)
        if check == "me":
            row = self.participant(db, cfg, uid, name, create=True)
            return ("me", self.profile(db, cfg, now, row)) if row else ("ignore", "")
        target = msg.reply_to_message_id
        if not db.execute(
            "SELECT 1 FROM ai_messages WHERE chat=? AND message=? AND kind='answer'", (chat, target)
        ).fetchone():
            return "ignore", ""
        session = self.session(db, cfg, now, chat, target)
        row = self.participant(db, cfg, uid, name, create=bool(session) and check == "admit")
        if not row or row["muted"] > now:
            return "ignore", ""
        if check == "verify":
            return ("ok", session) if session else ("ignore", "")
        used, total, left = self.usage(db, cfg, now, row)
        wait = math.ceil(row["last"] + row["cooldown"] - now)
        if not session:
            reason = "🔒 Диалог завершён. Начать новый диалог может только владелец."
        elif row["cooldown"] and wait > 0:
            reason = f"⏳ Подожди ещё {wait} сек."
        elif row["daily"] and used >= row["daily"]:
            reason = f"🚫 Дневной лимит исчерпан ({used}/{row['daily']}). Обновление через {left}."
        elif cfg.guest_limit and total + reserved >= cfg.guest_limit:
            reason = f"🚫 Общий лимит исчерпан. Обновление через {left}."
        if reason:
            strikes = [t for t in json.loads(row["strikes"]) if t > now - 60] + [now]
            spam = len(strikes) >= 10
            db.execute("UPDATE guests SET strikes=?, muted=?, name=? WHERE uid=?",
                       (json.dumps([] if spam else strikes), now + 900 if spam else 0, name, uid))
            return ("spam" if spam else "reject"), reason
        db.execute("UPDATE guests SET last=?, name=? WHERE uid=?", (now, name, uid))
        return "ok", session

    @staticmethod
    def log(db, cfg, now, msg, status, tokens):
        db.execute("INSERT INTO guest_usage VALUES (?,?,?,?,?,?,?)", (
            now, msg.from_user.id, nickname(msg.from_user), msg.chat.id,
            getattr(msg.chat, "title", None) or "ЛС", status, tokens or 0))

    def report(self, db, cfg, now, chat, action):
        users = db.execute(
            "SELECT name,uid FROM guests WHERE allowed=? OR (allowed=? AND ?) ORDER BY name",
            (INVITED, PUBLIC, cfg.guest_allow_all and action == "stats"),
        ).fetchall()
        if action == "users":
            return "👥 Гости\n" + ("\n".join(f"{n} · {u}" for n, u in users) or "Список пуст")
        if action == "logs":
            rows = db.execute("SELECT * FROM guest_usage ORDER BY rowid DESC LIMIT 15")
            return "📋 Последние запросы\n" + "\n".join(
                f"{datetime.fromtimestamp(t, ZoneInfo(cfg.guest_timezone)):%d.%m %H:%M} "
                f"{name[:40]} ({uid}) · {title[:40]} ({cid}) · {status} · ⚡ {tokens}"
                for t, uid, name, cid, title, status, tokens in rows)
        start, end = day_bounds(cfg.guest_timezone, now)
        count, tokens = db.execute("""SELECT COUNT(*), COALESCE(SUM(tokens),0) FROM guest_usage
            WHERE status='ok' AND stamp>=? AND stamp<?""", (start, end)).fetchone()
        if action == "stats":
            rows = db.execute("""SELECT uid,COUNT(*),SUM(tokens) FROM guest_usage
                WHERE status='ok' AND stamp>=? AND stamp<? GROUP BY uid""", (start, end))
            stats = {uid: (n, t) for uid, n, t in rows}
            return "📊 Сегодня\n" + ("\n".join(
                f"{name} · {stats.get(uid, (0,0))[0]} запросов · ⚡ {stats.get(uid, (0,0))[1]}"
                for name, uid in users) or "Нет гостей")
        blocked = db.execute("SELECT COUNT(*) FROM guest_blocks").fetchone()[0]
        active = db.execute("SELECT COUNT(*) FROM shared_sessions WHERE ?=0 OR owner_at>=?",
                            (cfg.pause, now-cfg.pause*3600)).fetchone()[0]
        return (f"👥 Управление гостями · {'🟢 вкл.' if cfg.guests else '🔴 выкл.'}\n"
                f"🔑 Доступ: {'всем' if cfg.guest_allow_all else 'белый список'}\n"
                f"👤 В белом списке: {len(users)} · 💬 Диалогов: {active}\n"
                f"📊 Сегодня: {count}/{cfg.guest_limit or '∞'} · ⚡ {tokens} ток.\n"
                f"🚫 Запрещённых чатов: {blocked} · Здесь: {'вкл.' if self.enabled(db,cfg,chat) else 'выкл.'}\n"
                f"🤖 {cfg.guest_model or cfg.model} · {cfg.guest_mode}\n"
                f"По умолчанию: 20/сутки, 0 сек., 2000 символов, 10 МБ\n"
                f"Пауза: {cfg.pause:g} ч. · {cfg.guest_timezone}")


class ChatGate:
    """One running turn per chat. Owners take the next free slot before guests."""
    def __init__(self):
        self.condition = asyncio.Condition()
        self.busy = False
        self.owners = 0

    @asynccontextmanager
    async def turn(self, guest=False):
        async with self.condition:
            if not guest:
                self.owners += 1
            try:
                await self.condition.wait_for(lambda: not self.busy and (not guest or not self.owners))
                self.busy = True
            finally:
                if not guest:
                    self.owners -= 1
                self.condition.notify_all()
        try:
            yield
        finally:
            async with self.condition:
                self.busy = False
                self.condition.notify_all()
