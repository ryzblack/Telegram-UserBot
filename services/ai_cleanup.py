"""Recognize reports sent before the AI module tracked service message IDs."""
import re

_UNIT = r"\d+ (?:д|ч|мин)\."
_DELAY = rf"(?:\n *↳ (?:сброс через {_UNIT}(?: {_UNIT}){{0,2}}|время сброса неизвестно|срок сброса наступил))?"
_PERCENT = r"(?:\d{1,3}(?:\.\d)?%|нет данных)"
_REPORTS = {
    "Управление гостями": re.compile(
        r"(?:✅ )?👥 Управление гостями · (?:🟢 вкл|🔴 выкл)\.\n"
        r"👤 Пользователей: \d+ · 💬 Диалогов: \d+\n"
        r"📊 Сегодня: \d+/(?:\d+|∞) · ⚡ \d+ ток\.\n"
        r"🚫 Запрещённых чатов: \d+ · Здесь: (?:вкл|выкл)\.\n"
        r"🤖 .+ · \w+\n"
        r"По умолчанию: \d+/сутки, \d+ сек\., \d+ символов, \d+ МБ\n"
        r"Пауза: [\d.]+ ч\. · [\w/+.-]+"
    ),
    "Остаток квоты Antigravity": re.compile(
        rf"📊 Остаток квоты Antigravity(?:\n\n.+\n⏳ 5 часов · {_PERCENT}{_DELAY}"
        rf"\n📅 Неделя · {_PERCENT}{_DELAY})+"
    ),
    "запросов": re.compile(r"📊 Сегодня(?:\n.+ · \d+ запросов · ⚡ \d+)+"),
    "Последние запросы": re.compile(
        r"📋 Последние запросы(?:\n\d{2}\.\d{2} \d{2}:\d{2} .{1,40} \(\d+\) · "
        r".{1,40} \(-?\d+\) · (?:ok|error|cancelled) · ⚡ \d+)+"
    ),
    "Обновление через": re.compile(
        r"👤 .+\n(?:🟢 Доступ разрешён|🔇 Блокировка ещё \d+ ч\. \d+ мин\.)\n"
        r"📊 Использовано: \d+/(?:\d+|∞)\n⚡ Осталось: (?:\d+|∞)\n"
        r"⏳ Интервал: \d+ сек\.\n🔄 Обновление через \d+ ч\. \d+ мин\."
    ),
}


def old_report(item):
    if getattr(item, "forward_origin", None) or getattr(item, "via_bot", None):
        return False
    text = (getattr(item, "text", None) or "").strip()
    return any(pattern.fullmatch(text) for pattern in _REPORTS.values())


def in_scope(item, msg, owner, cutoff):
    return (item.id != msg.id and not getattr(item, "empty", False)
            and item.chat.id == msg.chat.id and getattr(item.from_user, "id", None) == owner
            and getattr(item, "message_thread_id", None) == getattr(msg, "message_thread_id", None)
            and (cutoff is None or (item.date and item.date.timestamp() >= cutoff)))


async def find_reports(client, msg, cutoff, ids):
    # Finish pagination before deleting anything, so offsets stay valid.
    for query in _REPORTS:
        if query == "Последние запросы" and msg.chat.id != client.me.id:
            continue
        async for item in client.search_messages(msg.chat.id, query=query, from_user="me"):
            if in_scope(item, msg, client.me.id, cutoff) and old_report(item):
                ids.add(item.id)
