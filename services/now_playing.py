import asyncio
import re
from dataclasses import dataclass

import requests


PROVIDERS = {"spotify": "Spotify", "lastfm": "Last.fm", "librefm": "Libre.fm"}
FM_ENDPOINTS = {
    "lastfm": "https://ws.audioscrobbler.com/2.0/",
    "librefm": "https://libre.fm/2.0/",
}
MAX_COVER_BYTES = 2 * 1024 * 1024


@dataclass(frozen=True)
class Track:
    provider: str
    name: str
    artists: str
    spotify_url: str | None
    thumbnail: str | None
    album: str = ""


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
    album = item.get("album") or {}
    album_name = album.get("#text", "") if isinstance(album, dict) else album
    return Track(label, item["name"], item["artist"]["#text"], None, cover, album_name)


def _search_results(url: str, params: dict, key: str) -> list:
    try:
        response = requests.get(url, params=params, timeout=5)
        response.raise_for_status()
        results = response.json().get(key)
        if not isinstance(results, list):
            return []
        return [song for song in results if isinstance(song, dict)]
    except (requests.RequestException, ValueError, AttributeError):
        return []


def itunes_songs(artists: str, name: str, *, limit=1, country="US") -> list:
    return _search_results(
        "https://itunes.apple.com/search",
        {"term": f"{artists} {name}", "entity": "song", "limit": limit, "country": country},
        "results",
    )


def _music_key(value: str) -> str:
    return " ".join(re.findall(r"\w+", value.casefold())) if isinstance(value, str) else ""


def spotify_track_url(track: Track, token: str) -> str | None:
    response = requests.get(
        "https://api.spotify.com/v1/search",
        headers={"Authorization": f"Bearer {token}"},
        params={"q": f"track:{track.name} artist:{track.artists}", "type": "track", "limit": 10},
        timeout=5,
    )
    response.raise_for_status()
    artist, title, album = _music_key(track.artists), _music_key(track.name), _music_key(track.album)
    first = None
    for item in response.json()["tracks"]["items"]:
        if not item or item.get("is_playable") is False or _music_key(item.get("name")) != title:
            continue
        artists = [_music_key(a["name"]) for a in item["artists"]]
        if artist not in artists and artist != " ".join(artists):
            continue
        url = item.get("external_urls", {}).get("spotify")
        if not url or not url.startswith("https://open.spotify.com/track/"):
            continue
        if not album or _music_key(item.get("album", {}).get("name")) == album:
            return url
        first = first or url
    return first


def find_cover(track: Track) -> tuple[bytes | None, str | None]:
    # The US storefront often transliterates Cyrillic artist names.
    country = "RU" if re.search("[а-яё]", track.artists, re.I) else "US"
    songs = itunes_songs(track.artists, track.name, limit=10, country=country)
    match = _matching_release(track, (
        (song.get("artistName"), song.get("trackName"), song.get("collectionName"), song)
        for song in songs
        if isinstance(song.get("artworkUrl100"), str) and song["artworkUrl100"]
    ))
    if match:
        url = match["artworkUrl100"]
        image = _download_artwork(url.replace("/100x100bb.", "/600x600bb."), url)
        if image:
            return image, match.get("trackViewUrl")

    songs = _search_results(
        "https://api.deezer.com/search", {"q": f"{track.artists} {track.name}", "limit": 10}, "data"
    )
    album = _matching_release(track, (
        (song["artist"].get("name"), song.get("title"), song["album"].get("title"), song["album"])
        for song in songs
        if isinstance(song.get("artist"), dict) and isinstance(song.get("album"), dict)
        and (song["album"].get("cover_xl") or song["album"].get("cover_big"))
    ))
    if album:
        return _download_artwork(album.get("cover_xl"), album.get("cover_big")), None
    return None, None


def _matching_release(track: Track, candidates) -> dict | None:
    artist, title, album = _music_key(track.artists), _music_key(track.name), _music_key(track.album)
    match = None
    for singer, name, release, result in candidates:
        if _music_key(singer) != artist or _music_key(name) != title:
            continue
        if album and _music_key(release) == album:
            return result
        if match is None:
            match = result
    return match


def _download_artwork(*urls: str | None) -> bytes | None:
    for candidate in dict.fromkeys(url for url in urls if isinstance(url, str)):
        if not re.match(r"https://[a-z0-9.-]+\.(?:mzstatic\.com|dzcdn\.net)/", candidate):
            continue
        try:
            with requests.get(candidate, timeout=5, stream=True, allow_redirects=False) as response:
                if response.status_code != 200 or not response.headers.get("Content-Type", "").startswith("image/"):
                    continue
                data = bytearray()
                for chunk in response.iter_content(64 * 1024):
                    data.extend(chunk)
                    if len(data) > MAX_COVER_BYTES:
                        break
                if 0 < len(data) <= MAX_COVER_BYTES:
                    return bytes(data)
        except requests.RequestException:
            continue
    return None


def spotify_configured(config):
    fields = ("SPOTIFY_CLIENT_ID", "SPOTIFY_CLIENT_SECRET", "SPOTIFY_REFRESH_TOKEN")
    credentials = [getattr(config, field, "") for field in fields]
    return all(value and not value.startswith("your_spotify_") for value in credentials)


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

    configured = {
        "spotify": spotify_configured(config),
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
