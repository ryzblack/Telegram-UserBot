__MODULE__ = "X (Twitter) 📥"
__HELP__ = "<code>.x &lt;ссылка&gt;</code> — Скачать фото, видео и GIF из поста или по ответу"

import asyncio
from tempfile import TemporaryDirectory

import aiohttp
from pyrogram import Client, filters
from pyrogram.types import InputMediaPhoto, InputMediaVideo, Message

from services.x_media import MediaError, POST_LINK, download_post
from utils import ONLY_ME, PREFIXES, link_emoji


def post_id_from_message(msg):
    sources = [msg]
    if len(msg.command) == 1:
        sources.extend([getattr(msg, "quote", None), msg.reply_to_message])
    for source in sources:
        text = getattr(source, "text", None) or getattr(source, "caption", None)
        entities = getattr(source, "entities", None) or getattr(source, "caption_entities", None)
        links = [getattr(entity, "url", None) for entity in entities or []]
        for value in [text, *links]:
            match = POST_LINK.search(value or "")
            if match:
                return match.group(1)
    return None


async def send_media(client, msg, files, post_id):
    kwargs = {"chat_id": msg.chat.id, "message_thread_id": getattr(msg, "message_thread_id", None)}
    caption = f'<emoji id="{link_emoji}">🔗</emoji> <a href="https://x.com/i/status/{post_id}">Оригинал</a>'
    for start in range(0, len(files), 10):
        group = files[start:start + 10]
        if len(group) == 1:
            kind, path = group[0]
            if kind == "photo":
                await client.send_photo(photo=path, caption=caption, **kwargs)
            elif kind == "gif":
                await client.send_animation(animation=path, caption=caption, **kwargs)
            else:
                await client.send_video(video=path, caption=caption, **kwargs)
        else:
            album = []
            for index, (kind, path) in enumerate(group):
                media = InputMediaPhoto if kind == "photo" else InputMediaVideo
                album.append(media(path, caption=caption if index == 0 else ""))
            await client.send_media_group(media=album, **kwargs)


@Client.on_message(filters.command("x", prefixes=PREFIXES) & ONLY_ME)
async def twitter_handler(client: Client, msg: Message):
    post_id = post_id_from_message(msg)
    if not post_id:
        await msg.edit("❌ Укажите ссылку на пост x.com или twitter.com либо ответьте на сообщение с ней.")
        return

    await msg.edit("📥 <b>Скачиваю медиа из X...</b>")
    try:
        with TemporaryDirectory(prefix="userbot-x-") as directory:
            timeout = aiohttp.ClientTimeout(total=20, connect=5)
            async with aiohttp.ClientSession(timeout=timeout, headers={"User-Agent": "Telegram-UserBot"}) as session:
                files = await download_post(session, post_id, directory)
            await msg.edit("📤 <b>Загружаю в Telegram...</b>")
            await send_media(client, msg, files, post_id)
    except MediaError as exc:
        await msg.edit(f"❌ {exc}")
    except (aiohttp.ClientError, asyncio.TimeoutError):
        await msg.edit("❌ Ошибка соединения с X. Повторите позже.")
    except Exception:
        await msg.edit("❌ Не удалось скачать или отправить медиа из X.")
    else:
        await msg.delete()
