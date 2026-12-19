import re
from pathlib import Path

import aiohttp


POST_LINK = re.compile(
    r"(?<![\w./@:-])(?:https?://)?(?:(?:www|mobile|m)\.)?(?:x|twitter)\.com/"
    r"(?:[a-z0-9_]{1,15}|i/web)/status(?:es)?/([0-9]{1,20})(?![\w-])",
    re.IGNORECASE,
)
MAX_FILE_BYTES = 2 * 1024**3


class MediaError(Exception):
    pass


def check_status(status):
    if status == 429:
        raise MediaError("Слишком много запросов. Повторите позже.")
    if status in (401, 403, 404, 410):
        raise MediaError("Пост удалён, закрыт или недоступен.")
    if status != 200:
        raise MediaError("Сервис X временно недоступен.")


def media_items(tweet):
    media = tweet.get("media") or {}
    items = media.get("all") or (media.get("photos") or []) + (media.get("videos") or [])
    result = []
    for item in items:
        kind = item.get("type")
        if kind not in ("photo", "video", "gif"):
            continue
        url = item.get("url") or ""
        host = "pbs.twimg.com" if kind == "photo" else "video.twimg.com"
        if not url.startswith(f"https://{host}/"):
            raise MediaError("Недопустимая ссылка на медиа.")
        result.append((kind, url))
    return result


async def download_file(session, url, path, kind):
    timeout = aiohttp.ClientTimeout(total=300, connect=10, sock_read=30)
    async with session.get(url, timeout=timeout, allow_redirects=False) as response:
        check_status(response.status)
        expected = "image/" if kind == "photo" else "video/"
        if not response.content_type.startswith(expected) and response.content_type != "application/octet-stream":
            raise MediaError("Не удалось получить медиафайл.")
        size = 0
        with path.open("wb") as output:
            async for chunk in response.content.iter_chunked(256 * 1024):
                size += len(chunk)
                if size > MAX_FILE_BYTES:
                    raise MediaError("Размер файла превышает 2 ГБ.")
                output.write(chunk)
        if not size:
            raise MediaError("Сервис вернул пустой файл.")


async def download_post(session, post_id: str, directory: str):
    async with session.get(f"https://api.fxtwitter.com/status/{post_id}", allow_redirects=False) as response:
        check_status(response.status)
        data = await response.json()
    check_status(data["code"])
    tweet = data["tweet"]
    items = media_items(tweet) or media_items(tweet.get("quote") or {})
    if not items:
        raise MediaError("В посте нет фото, видео или GIF.")

    files = []
    for index, (kind, url) in enumerate(items):
        extension = "jpg" if kind == "photo" else "mp4"
        path = Path(directory) / f"{index}.{extension}"
        await download_file(session, url, path, kind)
        files.append((kind, str(path)))
    return files
