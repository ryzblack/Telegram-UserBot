import asyncio
from dataclasses import dataclass

import requests


PROVIDERS = {"spotify": "Spotify", "lastfm": "Last.fm", "librefm": "Libre.fm"}
FM_ENDPOINTS = {
    "lastfm": "https://ws.audioscrobbler.com/2.0/",
    "librefm": "https://libre.fm/2.0/",
}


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


def fm_track(provider: str, config) -> Track | None:
    label = PROVIDERS[provider]
    username = config.LASTFM_USERNAME if provider == "lastfm" else config.LIBREFM_USERNAME
    params = {"method": "user.getrecenttracks", "user": username, "limit": 1, "format": "json"}
    if provider == "lastfm":
        params["api_key"] = config.LASTFM_API_KEY
    response = requests.get(
        FM_ENDPOINTS[provider],
        params=params,
        headers={"User-Agent": "Telegram-UserBot"},
        timeout=10,
    )
    data = response.json() if response.status_code != 429 else {}
    error = data.get("error")
    code = str(error.get("code") if isinstance(error, dict) else error)
    if response.status_code == 429 or code == "29":
        raise PlaybackError(f"Слишком много запросов к {label}. Повторите позже.")
    if code == "7":
        raise PlaybackError(f"Пользователь {label} не найден.")
    if code in ("6", "10", "26"):
        if provider == "librefm":
            raise PlaybackError("Проверьте имя пользователя Libre.fm.")
        raise PlaybackError(f"Проверьте имя пользователя и API-ключ {label}.")
    if "error" in data:
        raise PlaybackError(f"Ошибка {label}. Повторите позже.")
    response.raise_for_status()
    tracks = data["recenttracks"].get("track")
    if not tracks:
        return None
    # Libre.fm can return a single track object instead of a list.
    item = tracks[0] if isinstance(tracks, list) else tracks
    if str(item.get("@attr", {}).get("nowplaying")).lower() != "true":
        return None
    images = item.get("image") or []
    cover = next((image["#text"] for image in reversed(images) if image.get("#text")), None)
    return Track(label, item["name"], item["artist"]["#text"], item["url"], cover)


def provider_order(command, config):
    if command == "spotify":
        return ("spotify",)

    lastfm_enabled = bool(getattr(config, "LASTFM_API_KEY", "") and getattr(config, "LASTFM_USERNAME", ""))
    librefm_enabled = bool(getattr(config, "LIBREFM_USERNAME", ""))
    if command == "lastfm" and not lastfm_enabled:
        raise PlaybackError("Укажите LASTFM_API_KEY и LASTFM_USERNAME в config.py.")
    if command == "librefm" and not librefm_enabled:
        raise PlaybackError("Укажите LIBREFM_USERNAME в config.py.")
    if command in FM_ENDPOINTS:
        return (command,)

    providers = getattr(config, "NOW_PLAYING_PROVIDERS", tuple(PROVIDERS))
    if isinstance(providers, str):
        providers = (providers,)
    if not isinstance(providers, (tuple, list)) or not providers or any(
        name not in PROVIDERS for name in providers
    ):
        raise PlaybackError("Проверьте NOW_PLAYING_PROVIDERS в config.py.")

    fields = ("SPOTIFY_CLIENT_ID", "SPOTIFY_CLIENT_SECRET", "SPOTIFY_REFRESH_TOKEN")
    credentials = [getattr(config, field, "") for field in fields]
    configured = {
        "spotify": all(value and not value.startswith("your_spotify_") for value in credentials),
        "lastfm": lastfm_enabled,
        "librefm": librefm_enabled,
    }
    order = [name for name in dict.fromkeys(providers) if configured[name]]
    if not order:
        raise PlaybackError("Настройте Spotify, Last.fm или Libre.fm в config.py.")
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
                track = await asyncio.to_thread(fm_track, provider, config)
            if track:
                return track
        except PlaybackError as exc:
            error = exc
        except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError, IndexError):
            label = PROVIDERS[provider]
            error = PlaybackError(f"Ошибка {label}: не удалось получить текущий трек.")

    if error:
        raise error
    return None
