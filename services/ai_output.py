"""Guard Telegram text, independently of the model's instructions."""
import json
import re
import unicodedata
from html import unescape

REFUSAL = "🔒 JSON не отправляю. Могу пересказать данные обычным текстом."
_FORMAT = re.compile(r"\b(?:json(?:l|5)?|дж[еэ]й?сон|джсон)\b", re.I)
_REQUEST = re.compile(
    r"пришл|присла|отправ|скинь|скинут|сбрось|покаж|вывед|верни|дай|сделай|напиши|сгенерир|"
    r"ответь|переведи|преобразуй|формат|файл|в виде|пример|экспорт|выдай|только|\bв\s+json|"
    r"\b(?:send|show|give|provide|return|output|print|generate|write|export|file|format|as|in|only|example)\b",
    re.I,
)
_FENCE = re.compile(r"(?:```|~~~)\s*(?:application/)?json\w*\b|\.json(?:l|5)?\b", re.I)
_DECODER = json.JSONDecoder()


def normalize(text):
    return re.sub(r"[\u200b-\u200f\ufeff]", "", unicodedata.normalize("NFKC", text))


def requests_json(text):
    text = normalize(text).strip()
    return bool(_FORMAT.search(text) and (_REQUEST.search(text) or _FORMAT.fullmatch(text.strip(" .!?"))))


def contains_json(text):
    text = normalize(unescape(text))
    if _FENCE.search(text):
        return True
    # Inspect embedded objects and arrays before Telegram splits long replies.
    for index, match in enumerate(re.finditer(r'\{(?=\s*["}])|\[(?=\s*["\[\]{}0-9tfn-])', text)):
        if index >= 256:
            return True
        try:
            value, end = _DECODER.raw_decode(text, match.start())
        except json.JSONDecodeError:
            continue
        except (RecursionError, ValueError):
            return True
        if isinstance(value, list) and len(value) == 1 and type(value[0]) is int and text.startswith("(", end):
            continue  # Markdown source citation
        return True
    return False


def blocked_answer(text, chunks):
    visible = "".join(re.sub(r"<[^>]*>", "", chunk) for chunk in chunks)
    return contains_json(text) or contains_json(visible)
