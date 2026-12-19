__MODULE__ = "Spotify, Last.fm и Libre.fm 🎧"
__HELP__ = (
    "<code>.spotify</code> — Какой трек сейчас играет в Spotify\n"
    "<code>.lastfm</code> — Текущий трек Last.fm\n"
    "<code>.librefm</code> — Текущий трек Libre.fm\n"
    "<code>.np</code> — Текущий трек по приоритету из config.py"
)

import asyncio
import html
import json
import re
import urllib.parse
from io import BytesIO

import config
import requests
from pyrogram import Client, filters
from pyrogram.types import Message
from services.now_playing import PROVIDERS, PlaybackError, Track, current_track, itunes_cover, itunes_songs
from utils import ONLY_ME, PREFIXES, spotify_get_access_token, link_emoji, spotify_emoji

SONGLINK_API_KEY = getattr(config, "SONGLINK_API_KEY", None)


def search_links(encoded_query):
    return {
        "youtubeMusic": f"https://music.youtube.com/search?q={encoded_query}",
        "yandex": f"https://music.yandex.ru/search?text={encoded_query}",
        "soundcloud": f"https://soundcloud.com/search?q={encoded_query}",
    }


def get_music_links(spotify_url: str, name: str, artists: str):
    """
    Получает ссылки на другие платформы:
    1. Через официальный API Songlink (если задан ключ в config.py).
    2. Путём парсинга веб-страницы song.link (Next.js data без ключа).
    3. Apple Music через бесплатный официальный iTunes Search API.
    4. Fallback на прямой поиск (YouTube Music, Yandex, SoundCloud).
    """
    links = {}
    fallback_thumbnail = None
    encoded_query = urllib.parse.quote_plus(f"{artists} {name}")

    # 1. Если задан ключ Songlink API
    if SONGLINK_API_KEY:
        try:
            sl_url = f"https://api.song.link/v1-alpha.1/links?url={spotify_url}&key={SONGLINK_API_KEY}"
            r = requests.get(sl_url, timeout=10)
            if r.status_code == 200:
                sl_data = r.json()
                for p in ["appleMusic", "yandex", "youtubeMusic", "soundcloud"]:
                    p_info = sl_data.get("linksByPlatform", {}).get(p)
                    if p_info and "url" in p_info:
                        links[p] = p_info["url"]
                return links, None
        except Exception as e:
            print(f"Songlink API key error: {type(e).__name__}")

    # 2. Извлечение ссылок из веб-страницы song.link
    try:
        r = requests.get(
            f"https://song.link/{spotify_url}",
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
            timeout=8
        )
        if r.status_code == 200:
            match = re.search(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', r.text)
            if match:
                data = json.loads(match.group(1))
                page_data = data.get("props", {}).get("pageProps", {}).get("pageData", {})
                for s in page_data.get("sections", []):
                    if not fallback_thumbnail and s.get("thumbnailUrl"):
                        fallback_thumbnail = s.get("thumbnailUrl")
                    for l in s.get("links", []):
                        plat = l.get("platform")
                        p_url = l.get("url")
                        if plat and p_url:
                            links[plat] = p_url
    except Exception as e:
        print(f"Song.link scrape error: {e}")

    # 3. Apple Music через iTunes Search API
    if "appleMusic" not in links:
        songs = itunes_songs(artists, name)
        if songs and songs[0].get("trackViewUrl"):
            links["appleMusic"] = songs[0]["trackViewUrl"]

    # 4. Fallback-ссылки на поиск
    for platform, url in search_links(encoded_query).items():
        links.setdefault(platform, url)

    return links, fallback_thumbnail


def format_track(track: Track, links: dict) -> str:
    icon = f'<emoji id="{spotify_emoji}">🎧</emoji>' if track.provider == "Spotify" else "🎧"
    caption = (
        f'{icon} <b>Сейчас играет:</b>\n'
        f'<b>{html.escape(track.artists)} — {html.escape(track.name)}</b>\n\n'
        f'<emoji id="{link_emoji}">🔗</emoji> <b>{track.provider}:</b> '
        f'<a href="{html.escape(track.url)}">слушать</a>'
    )
    platforms = [
        ("appleMusic", "Apple Music"),
        ("yandex", "Яндекс Музыка"),
        ("youtubeMusic", "YouTube Music"),
        ("soundcloud", "SoundCloud"),
    ]
    added = False
    for key, label in platforms:
        url = links.get(key)
        if url:
            caption += f'\n<emoji id="{link_emoji}">🔗</emoji> <b>{label}:</b> <a href="{html.escape(url)}">слушать</a>'
            added = True

    if not added:
        caption += "\n\n<i>Другие платформы не найдены</i>"
    return caption


async def send_track(client, msg, track: Track):
    thumbnail = track.thumbnail
    if track.provider == "Spotify":
        await msg.edit(f'<emoji id="{link_emoji}">🔗</emoji> <i>Ищу ссылки на других платформах...</i>')
        links, fallback = await asyncio.to_thread(get_music_links, track.url, track.name, track.artists)
        thumbnail = thumbnail or fallback
    else:
        links = search_links(urllib.parse.quote_plus(f"{track.artists} {track.name}"))
        if not thumbnail:
            data, apple_url = await asyncio.to_thread(itunes_cover, track)
            if data:
                thumbnail = BytesIO(data)
                thumbnail.name = "cover.jpg"
                if apple_url:
                    links["appleMusic"] = apple_url

    caption = format_track(track, links)
    if isinstance(thumbnail, BytesIO) or (thumbnail and thumbnail.startswith(("https://", "http://"))):
        try:
            await client.send_photo(
                chat_id=msg.chat.id,
                photo=thumbnail,
                caption=caption,
                disable_notification=True,
                message_thread_id=getattr(msg, "message_thread_id", None),
            )
        except Exception:
            pass
        else:
            await msg.delete()
            return
        finally:
            if isinstance(thumbnail, BytesIO):
                thumbnail.close()

    await client.edit_message_text(
        chat_id=msg.chat.id,
        message_id=msg.id,
        text=caption,
        disable_web_page_preview=True,
    )


@Client.on_message(filters.command([*PROVIDERS, "np"], prefixes=PREFIXES) & ONLY_ME)
async def spotify_handler(client: Client, msg: Message):
    await msg.edit("🎧 <i>Получаю текущий трек...</i>")
    try:
        track = await current_track(msg.command[0].lower(), config, spotify_get_access_token)
        if not track:
            await msg.edit("⏹ Сейчас ничего не играет.")
            return
        await send_track(client, msg, track)
    except PlaybackError as exc:
        await msg.edit(f"❌ {exc}")
    except Exception:
        await msg.edit("❌ Не удалось показать текущий трек.")
