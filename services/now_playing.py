import asyncio
from dataclasses import dataclass

import requests


@dataclass(frozen=True)
class Track:
    provider: str
    name: str
    artists: str
    url: str
    thumbnail: str | None


class PlaybackError(Exception):
    pass


def spotify_track(token: str, include_paused: bool) -> Track | None:
    response = requests.get(
        "https://api.spotify.com/v1/me/player/currently-playing",
        headers={"Authorization": f"Bearer {token}"},
        timeout=10,
    )
    if response.status_code == 204:
        return None
    response.raise_for_status()
    data = response.json()
    item = data["item"]
    if not item or (not include_paused and data.get("is_playing") is False):
        return None
    images = item.get("album", {}).get("images") or []
    return Track(
        "Spotify", item["name"], ", ".join(a["name"] for a in item["artists"]),
        item["external_urls"]["spotify"], images[0].get("url") if images else None,
    )


def lastfm_track(api_key: str, username: str) -> Track | None:
    response = requests.get(
        "https://ws.audioscrobbler.com/2.0/",
        params={
            "method": "user.getrecenttracks", "user": username, "api_key": api_key,
            "limit": 1, "format": "json",
        },
        headers={"User-Agent": "Telegram-UserBot"},
        timeout=10,
    )
    data = response.json() if response.status_code != 429 else {}
    if response.status_code == 429 or data.get("error") == 29:
        raise PlaybackError("Слишком много запросов к Last.fm. Повторите позже.")
    if data.get("error") in (6, 10, 26):
        raise PlaybackError("Проверьте имя пользователя и API-ключ Last.fm.")
    if "error" in data:
        raise PlaybackError("Ошибка Last.fm. Повторите позже.")
    response.raise_for_status()
    tracks = data["recenttracks"]["track"]
    if not tracks or str(tracks[0].get("@attr", {}).get("nowplaying")).lower() != "true":
        return None
    item = tracks[0]
    images = item.get("image") or []
    cover = next((image["#text"] for image in reversed(images) if image.get("#text")), None)
    return Track("Last.fm", item["name"], item["artist"]["#text"], item["url"], cover)


def provider_order(command, config):
    if command == "spotify":
        return ("spotify",)

    lastfm_enabled = bool(getattr(config, "LASTFM_API_KEY", "") and getattr(config, "LASTFM_USERNAME", ""))
    if command == "lastfm":
        if not lastfm_enabled:
            raise PlaybackError("Укажите LASTFM_API_KEY и LASTFM_USERNAME в config.py.")
        return ("lastfm",)

    providers = getattr(config, "NOW_PLAYING_PROVIDERS", ("spotify", "lastfm"))
    if isinstance(providers, str):
        providers = (providers,)
    if not isinstance(providers, (tuple, list)) or not providers or any(
        name not in ("spotify", "lastfm") for name in providers
    ):
        raise PlaybackError("Проверьте NOW_PLAYING_PROVIDERS в config.py.")

    fields = ("SPOTIFY_CLIENT_ID", "SPOTIFY_CLIENT_SECRET", "SPOTIFY_REFRESH_TOKEN")
    credentials = [getattr(config, field, "") for field in fields]
    configured = {
        "spotify": all(value and not value.startswith("your_spotify_") for value in credentials),
        "lastfm": lastfm_enabled,
    }
    order = [name for name in dict.fromkeys(providers) if configured[name]]
    if not order:
        raise PlaybackError("Настройте Spotify или Last.fm в config.py.")
    return order


async def current_track(command, config, get_token) -> Track | None:
    error = None
    for provider in provider_order(command, config):
        try:
            if provider == "spotify":
                token = await get_token()
                if not token:
                    raise PlaybackError("Не получил access token.")
                track = await asyncio.to_thread(spotify_track, token, command == "spotify")
            else:
                track = await asyncio.to_thread(lastfm_track, config.LASTFM_API_KEY, config.LASTFM_USERNAME)
            if track:
                return track
        except PlaybackError as exc:
            error = exc
        except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError, IndexError):
            label = "Spotify" if provider == "spotify" else "Last.fm"
            error = PlaybackError(f"Ошибка {label}: не удалось получить текущий трек.")

    if error:
        raise error
    return None
