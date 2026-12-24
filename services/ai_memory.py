"""SQLite storage for global preferences and separate per-chat conversations."""

import json
import sqlite3
import time
from contextlib import closing
from dataclasses import asdict, dataclass
from pathlib import Path

import tiktoken


GUEST_SCHEMA = """
CREATE TABLE IF NOT EXISTS guests (
    uid INTEGER PRIMARY KEY, name TEXT, allowed INTEGER DEFAULT 1,
    daily INTEGER DEFAULT 20, cooldown INTEGER DEFAULT 0, muted REAL DEFAULT 0,
    last REAL DEFAULT 0, reset REAL DEFAULT 0, strikes TEXT DEFAULT '[]');
CREATE TABLE IF NOT EXISTS guest_blocks (chat INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS shared_sessions (chat INTEGER PRIMARY KEY, session TEXT, owner_at REAL);
CREATE TABLE IF NOT EXISTS shared_answers (
    chat INTEGER, message INTEGER, session TEXT, PRIMARY KEY(chat, message));
CREATE TRIGGER IF NOT EXISTS discard_session_answers AFTER DELETE ON shared_sessions
BEGIN DELETE FROM shared_answers WHERE chat=OLD.chat; END;
CREATE TABLE IF NOT EXISTS guest_usage (
    stamp REAL, uid INTEGER, name TEXT, chat INTEGER, title TEXT, status TEXT, tokens INTEGER);
CREATE INDEX IF NOT EXISTS guest_day ON guest_usage(stamp);
"""


@dataclass
class Settings:
    model: str = "auto"
    memory: int = 40000
    pause: float = 1.5
    mode: str = "medium"
    system: str = ""
    guests: bool = False
    guest_allow_all: bool = False
    guest_limit: int = 100
    guest_timezone: str = "Europe/Moscow"
    guest_model: str = ""
    guest_mode: str = "low"

    def __post_init__(self):
        # Migrate the former presentation styles to CLI reasoning effort.
        self.mode = {"normal": "medium", "concise": "low", "detailed": "high",
                     "creative": "medium"}.get(self.mode, self.mode)


def trim(turns, limit):
    """Keep the newest complete exchanges that fit the serialized history budget."""
    if not turns:
        return []
    tokenizer = tiktoken.get_encoding("cl100k_base")
    kept = []
    for turn in reversed(turns):
        limit -= len(tokenizer.encode_ordinary(turn + "\n"))
        if limit < 0:
            break
        kept.append(turn)
    return kept[::-1]


class Memory:
    def __init__(self, path="ai.sqlite3"):
        self.path = Path(path)
        self.initialized = False

    def connect(self):
        if self.initialized:
            return sqlite3.connect(self.path)
        try:
            self.path.touch(mode=0o600, exist_ok=False)
        except FileExistsError:
            pass
        db = sqlite3.connect(self.path)
        db.execute("CREATE TABLE IF NOT EXISTS preferences (name TEXT PRIMARY KEY, value TEXT)")
        db.execute("""CREATE TABLE IF NOT EXISTS dialogs (
            chat INTEGER PRIMARY KEY, updated REAL, history TEXT)""")
        db.execute("""CREATE TABLE IF NOT EXISTS ai_messages (
            chat INTEGER, message INTEGER, kind TEXT, PRIMARY KEY(chat, message))""")
        db.executescript(GUEST_SCHEMA)
        # Existing installations stored a 15-second delay on every guest.
        # Run once so later manual cooldowns survive restarts.
        with db:
            if db.execute("PRAGMA user_version").fetchone()[0] == 0:
                db.execute("UPDATE guests SET cooldown=0, last=0")
                db.execute("PRAGMA user_version=1")
        self.initialized = True
        return db

    def mark(self, chat, message, kind):
        with closing(self.connect()) as db, db:
            db.execute("INSERT OR REPLACE INTO ai_messages VALUES (?, ?, ?)", (chat, message, kind))

    def kind(self, chat, message):
        with closing(self.connect()) as db:
            row = db.execute("SELECT kind FROM ai_messages WHERE chat=? AND message=?", (chat, message)).fetchone()
            return row[0] if row else None

    def message_ids(self, chat):
        with closing(self.connect()) as db:
            return [row[0] for row in db.execute(
                "SELECT message FROM ai_messages WHERE chat=? ORDER BY message DESC",
                (chat,),
            )]

    def unmark_messages(self, chat, ids):
        rows = [(chat, mid) for mid in ids]
        with closing(self.connect()) as db, db:
            db.executemany("DELETE FROM shared_answers WHERE chat=? AND message=?", rows)
            db.executemany("DELETE FROM ai_messages WHERE chat=? AND message=?", rows)

    def settings(self, db=None):
        if db is None:
            with closing(self.connect()) as connection:
                return self.settings(connection)
        return Settings(**{k: json.loads(v) for k, v in db.execute("SELECT * FROM preferences")})

    def set(self, name, value):
        if name not in asdict(Settings()):
            raise ValueError(name)
        with closing(self.connect()) as db, db:
            db.execute("INSERT OR REPLACE INTO preferences VALUES (?, ?)", (name, json.dumps(value)))

    def clear(self, chat):
        with closing(self.connect()) as db, db:
            db.execute("DELETE FROM shared_sessions WHERE chat=?", (chat,))
            db.execute("DELETE FROM dialogs WHERE chat = ?", (chat,))

    def history(self, chat, settings):
        with closing(self.connect()) as db, db:
            row = db.execute("SELECT updated, history FROM dialogs WHERE chat = ?", (chat,)).fetchone()
            if not row:
                return []
            if settings.pause and time.time() - row[0] > settings.pause * 3600:
                db.execute("DELETE FROM dialogs WHERE chat = ?", (chat,))
                return []
            return trim(json.loads(row[1]), settings.memory)

    def save(self, chat, history, prompt, answer, limit):
        now = time.time()
        turn = json.dumps({"user": prompt, "assistant": answer, "time": int(now)}, ensure_ascii=False)
        history = trim([*history, turn], limit)
        with closing(self.connect()) as db, db:
            db.execute("INSERT OR REPLACE INTO dialogs VALUES (?, ?, ?)", (chat, now, json.dumps(history, ensure_ascii=False)))
