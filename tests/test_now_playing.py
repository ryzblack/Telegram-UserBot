import unittest
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import requests

from tests.stubs import install_pyrogram_stubs

install_pyrogram_stubs()

from modules import spotify
from services.now_playing import PlaybackError, current_track
from utils import link_emoji, spotify_emoji


def response(payload=None, status=200):
    result = Mock(status_code=status)
    result.json.return_value = payload
    return result


def lastfm_result(playing=True):
    item = {
        "artist": {"#text": "A & B"}, "name": "<Title>", "url": "https://www.last.fm/music/A/_/Title",
        "image": [{"#text": "https://small"}, {"#text": "https://large"}, {"#text": ""}],
    }
    if playing:
        item["@attr"] = {"nowplaying": "true"}
    return response({"recenttracks": {"track": [item]}})


def librefm_result(playing=True):
    item = {
        "artist": {"#text": "A & B", "mbid": ""}, "name": "Song",
        "album": {"#text": "Record"},
        "url": "https://libre.fm/artist/A+%26+B/album/Record/track/Song",
        "date": {"uts": "1797627818"},
    }
    if playing:
        item["@attr"] = {"nowplaying": "true"}
    return response({"recenttracks": {"track": item}})


def itunes_song(**fields):
    song = {
        "artistName": "A & B", "trackName": "Song", "collectionName": "Record",
        "artworkUrl100": "https://is1-ssl.mzstatic.com/image/record/100x100bb.jpg",
        "trackViewUrl": "https://music.apple.com/album/record",
    }
    return {**song, **fields}


def cover_response(content_type="image/jpeg"):
    result = response()
    result.headers = {"Content-Type": content_type}
    result.iter_content.return_value = [b"jpeg", b"data"]
    return nullcontext(result)


def spotify_result(playing=True):
    return response({
        "is_playing": playing,
        "item": {
            "artists": [{"name": "First"}, {"name": "Second"}],
            "name": "Song", "external_urls": {"spotify": "https://open.spotify.com/track/id"},
            "album": {"images": [{"url": "https://cover"}]},
        },
    })


class NowPlayingTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.config = SimpleNamespace(
            SPOTIFY_CLIENT_ID="id", SPOTIFY_CLIENT_SECRET="secret", SPOTIFY_REFRESH_TOKEN="refresh",
            LASTFM_USERNAME="user", LASTFM_API_KEY="private-key",
        )
        self.get_token = AsyncMock(return_value="token")
        self.msg = SimpleNamespace(
            command=["spotify"], chat=SimpleNamespace(id=1), id=2, message_thread_id=3,
            edit=AsyncMock(), delete=AsyncMock(),
        )
        self.client = AsyncMock()
        get = patch("requests.get")
        self.get = get.start()
        self.addCleanup(get.stop)

    async def lookup(self, command="np"):
        return await current_track(command, self.config, self.get_token)

    async def run_handler(self):
        with patch.object(spotify, "config", self.config), patch.object(
            spotify, "spotify_get_access_token", self.get_token
        ):
            await spotify.spotify_handler(self.client, self.msg)

    async def test_default_priority_and_lastfm_only(self):
        self.get.side_effect = [spotify_result(), lastfm_result()]
        self.assertEqual((await self.lookup()).provider, "Spotify")
        self.assertEqual(self.get.call_count, 1)
        self.config.NOW_PLAYING_PROVIDERS = ("lastfm",)
        track = await self.lookup()
        self.assertEqual((track.provider, track.thumbnail), ("Last.fm", "https://large"))
        self.get_token.assert_awaited_once()
        self.assertEqual(self.get.call_args.kwargs["params"], {
            "method": "user.getrecenttracks", "user": "user", "api_key": "private-key", "limit": 1, "format": "json"
        })

    async def test_skips_missing_or_example_spotify_settings(self):
        self.get.return_value = lastfm_result()
        self.config.SPOTIFY_CLIENT_ID = "your_spotify_client_id_here"
        self.assertEqual((await self.lookup()).provider, "Last.fm")
        del self.config.SPOTIFY_CLIENT_ID
        self.assertEqual((await self.lookup()).provider, "Last.fm")
        self.get_token.assert_not_awaited()

    async def test_falls_back_on_idle_paused_or_failed_spotify(self):
        for result in (response(status=204), spotify_result(False), requests.Timeout(), response({})):
            self.get.side_effect = [result, lastfm_result()]
            self.assertEqual((await self.lookup()).provider, "Last.fm")
        self.get_token.return_value = None
        self.get.side_effect = [lastfm_result()]
        self.assertEqual((await self.lookup()).provider, "Last.fm")

    async def test_lastfm_first_ignores_scrobbles_and_falls_back_on_error(self):
        self.config.NOW_PLAYING_PROVIDERS = ("lastfm", "spotify")
        for result in (lastfm_result(False), response({"error": 29}), response({"recenttracks": {"track": []}})):
            self.get.side_effect = [result, spotify_result()]
            self.assertEqual((await self.lookup()).provider, "Spotify")

    async def test_lastfm_direct_errors_and_history(self):
        self.get.side_effect = [
            lastfm_result(False), response(status=429), response({"error": 10}),
            requests.Timeout("api_key=private-key"),
        ]
        self.assertIsNone(await self.lookup("lastfm"))
        for expected in ("Слишком много", "API-ключ", "Ошибка Last.fm"):
            with self.assertRaisesRegex(PlaybackError, expected) as error:
                await self.lookup("lastfm")
            self.assertNotIn("private-key", str(error.exception))
        self.get_token.assert_not_awaited()

    async def test_librefm_direct_without_key_or_cover(self):
        self.msg.command = ["librefm"]
        self.config.SPOTIFY_CLIENT_ID = ""
        self.config.NOW_PLAYING_PROVIDERS = ("spotify", "lastfm")
        self.config.LIBREFM_USERNAME = "listener"
        self.get.side_effect = [
            librefm_result(),
            response({"results": [itunes_song(artistName="Someone else"), itunes_song(trackName="Cover")]}),
            response({"data": []}),
        ]
        await self.run_handler()
        libre, search, deezer = self.get.call_args_list
        self.assertEqual(libre.args[0], "https://libre.fm/2.0/")
        self.assertEqual(libre.kwargs["params"], {
            "method": "user.getrecenttracks", "user": "listener", "limit": 1, "format": "json",
        })
        self.assertEqual(search.args[0], "https://itunes.apple.com/search")
        self.assertEqual(search.kwargs["params"]["term"], "A & B Song")
        self.assertEqual(deezer.args[0], "https://api.deezer.com/search")
        text = self.client.edit_message_text.await_args.kwargs["text"]
        self.assertIn("A &amp; B — Song", text)
        self.assertNotIn("libre.fm", text.lower())
        self.assertIn('<b>Spotify:</b> <a href="https://open.spotify.com/search/A%20%26%20B%20Song">найти</a>', text)
        self.client.send_photo.assert_not_awaited()
        self.get_token.assert_not_awaited()

    async def test_librefm_deezer_cover_when_itunes_returns_no_results(self):
        self.msg.command = ["librefm"]
        self.config = SimpleNamespace(LIBREFM_USERNAME="listener")
        artist, title = "Валентин Дядька", "Onlyfans Paradise"
        item = librefm_result().json()["recenttracks"]["track"]
        item.update(artist={"#text": artist}, name=title, album={"#text": title})
        url = "https://cdn-images.dzcdn.net/images/cover/record/1000x1000.jpg"
        song = {"title": title, "artist": {"name": artist}, "album": {"title": title, "cover_xl": url}}
        self.get.side_effect = [
            response({"recenttracks": {"track": item}}),
            response({"resultCount": 0, "results": []}),
            response({"data": [
                dict(song, artist={"name": "Other"}),
                dict(song, album={"title": "Compilation", "cover_big": "https://cdn-images.dzcdn.net/other.jpg"}),
                song,
            ]}),
            cover_response(),
        ]
        await self.run_handler()
        _, itunes, deezer, download = self.get.call_args_list
        self.assertEqual(itunes.kwargs["params"]["country"], "RU")
        self.assertEqual(deezer.kwargs["params"], {"q": f"{artist} {title}", "limit": 10})
        self.assertEqual(download.args[0], url)
        self.assertFalse(download.kwargs["allow_redirects"])
        self.client.send_photo.assert_awaited_once()
        sent = self.client.send_photo.await_args.kwargs
        self.assertIn(f"{artist} — {title}", sent["caption"])
        self.assertIn("<b>Spotify:</b>", sent["caption"])
        self.assertNotIn("Apple Music", sent["caption"])
        self.assertTrue(sent["photo"].closed)
        self.msg.delete.assert_awaited_once()

    async def test_np_uploads_librefm_cover_from_matching_album(self):
        self.msg.command = ["np"]
        self.config = SimpleNamespace(LIBREFM_USERNAME="listener")
        self.get.side_effect = [
            librefm_result(),
            response({"results": [
                itunes_song(collectionName="Hits", artworkUrl100="https://is1-ssl.mzstatic.com/hits.jpg"),
                itunes_song(trackName="SONG"),
            ]}),
            cover_response(),
        ]
        uploads = []
        self.client.send_photo.side_effect = lambda **kwargs: uploads.append(kwargs["photo"].read())
        await self.run_handler()
        self.assertEqual(self.get.call_args.args[0], "https://is1-ssl.mzstatic.com/image/record/600x600bb.jpg")
        self.assertEqual(uploads, [b"jpegdata"])
        sent = self.client.send_photo.await_args.kwargs
        self.assertEqual(sent["message_thread_id"], 3)
        self.assertNotIn("libre.fm", sent["caption"].lower())
        self.assertIn("<b>Spotify:</b>", sent["caption"])
        self.assertIn("https://music.apple.com/album/record", sent["caption"])
        self.assertTrue(sent["photo"].closed)
        self.msg.delete.assert_awaited_once()
        self.client.edit_message_text.assert_not_awaited()

    async def test_np_retries_smaller_deezer_cover_after_download_failure(self):
        self.msg.command = ["np"]
        self.config = SimpleNamespace(LIBREFM_USERNAME="listener")
        album = {
            "cover_xl": "https://cdn-images.dzcdn.net/large.jpg",
            "cover_big": "https://cdn-images.dzcdn.net/small.jpg",
        }
        self.get.side_effect = [
            librefm_result(), response({"results": [itunes_song()]}), requests.Timeout(), requests.Timeout(),
            response({"data": [{"artist": {"name": "A & B"}, "title": "Song", "album": album}]}),
            cover_response("text/html"), cover_response(),
        ]
        await self.run_handler()
        self.assertEqual(self.get.call_args.args[0], album["cover_big"])
        self.client.send_photo.assert_awaited_once()

    async def test_librefm_retries_original_artwork_size(self):
        self.msg.command = ["librefm"]
        self.config = SimpleNamespace(LIBREFM_USERNAME="listener")
        self.get.side_effect = [
            librefm_result(), response({"results": [itunes_song()]}), cover_response("text/html"), cover_response(),
        ]
        await self.run_handler()
        self.assertEqual(self.get.call_args.args[0], itunes_song()["artworkUrl100"])
        self.client.send_photo.assert_awaited_once()

    async def test_librefm_artwork_failures_keep_text(self):
        self.msg.command = ["librefm"]
        self.config = SimpleNamespace(LIBREFM_USERNAME="listener")
        for replies in (
            [requests.Timeout(), requests.Timeout()],
            [response({"results": [itunes_song(artworkUrl100="https://untrusted.example/cover.jpg")]}),
             response({"data": [None, {"album": None}]})],
            [response({"results": [itunes_song()]}), requests.Timeout(), requests.Timeout(),
             response({"error": {"code": 4}})],
            [response({"results": []}), response({"data": [
                {"artist": {"name": "A & B"}, "title": "Song (Live)",
                 "album": {"cover_big": "https://cdn-images.dzcdn.net/live.jpg"}},
            ]})],
        ):
            self.get.side_effect = [librefm_result(), *replies]
            self.client.edit_message_text.reset_mock()
            await self.run_handler()
            self.assertIn("A &amp; B — Song", self.client.edit_message_text.await_args.kwargs["text"])
        self.client.send_photo.assert_not_awaited()
        self.msg.delete.assert_not_awaited()

    async def test_default_fallback_sends_key_only_to_lastfm(self):
        self.config.LIBREFM_USERNAME = "listener"
        item = librefm_result().json()["recenttracks"]["track"]
        self.get.side_effect = [
            response(status=204), lastfm_result(False), response({"recenttracks": {"track": [item, {}]}}),
        ]
        self.assertEqual((await self.lookup()).provider, "Libre.fm")
        _, lastfm, librefm = self.get.call_args_list
        self.assertEqual(lastfm.kwargs["params"]["api_key"], "private-key")
        self.assertNotIn("api_key", librefm.kwargs["params"])
        self.assertEqual(librefm.kwargs["params"]["user"], "listener")

    async def test_librefm_priority_and_idle_history(self):
        self.config.LIBREFM_USERNAME = "listener"
        self.config.NOW_PLAYING_PROVIDERS = ("librefm", "spotify")
        self.get.side_effect = [librefm_result(), librefm_result(False), spotify_result()]
        self.assertEqual((await self.lookup()).provider, "Libre.fm")
        self.get_token.assert_not_awaited()
        self.assertEqual((await self.lookup()).provider, "Spotify")

    async def test_librefm_only_errors_and_empty_history(self):
        self.config = SimpleNamespace(LIBREFM_USERNAME="listener")
        self.get.side_effect = [
            response({"recenttracks": {"@attr": {"totalPages": "0"}}}),
            response({"error": {"code": "7", "#text": "Invalid resource specified"}}),
            response({"error": {"code": "6"}}),
            response({"error": {"code": "29"}}), requests.Timeout(),
        ]
        self.assertIsNone(await self.lookup())
        for expected in ("не найден", "имя пользователя Libre.fm", "Слишком много", "Ошибка Libre.fm"):
            with self.assertRaisesRegex(PlaybackError, expected):
                await self.lookup("librefm")
        self.get_token.assert_not_awaited()

    async def test_invalid_or_missing_config(self):
        self.config = SimpleNamespace()
        with self.assertRaisesRegex(PlaybackError, "LIBREFM_USERNAME"):
            await self.lookup("librefm")
        with self.assertRaisesRegex(PlaybackError, "LASTFM_API_KEY"):
            await self.lookup("lastfm")
        with self.assertRaisesRegex(PlaybackError, "Настройте"):
            await self.lookup()
        self.config.NOW_PLAYING_PROVIDERS = ("unknown",)
        with self.assertRaisesRegex(PlaybackError, "NOW_PLAYING_PROVIDERS"):
            await self.lookup()
        self.get.assert_not_called()

    async def test_spotify_direct_preserves_caption_cover_and_paused_item(self):
        self.config.NOW_PLAYING_PROVIDERS = ("lastfm",)
        self.get.return_value = spotify_result(False)
        with patch.object(spotify, "get_music_links", return_value=({"appleMusic": "https://apple"}, None)):
            await self.run_handler()
        caption = (
            f'<emoji id="{spotify_emoji}">🎧</emoji> <b>Сейчас играет:</b>\n'
            '<b>First, Second — Song</b>\n\n'
            f'<emoji id="{link_emoji}">🔗</emoji> <b>Spotify:</b> <a href="https://open.spotify.com/track/id">слушать</a>\n'
            f'<emoji id="{link_emoji}">🔗</emoji> <b>Apple Music:</b> <a href="https://apple">слушать</a>'
        )
        self.client.send_photo.assert_awaited_once_with(
            chat_id=1, photo="https://cover", caption=caption, disable_notification=True, message_thread_id=3,
        )
        self.msg.delete.assert_awaited_once()

    async def test_spotify_direct_does_not_fall_back(self):
        self.get.return_value = response(status=204)
        await self.run_handler()
        self.assertEqual(self.msg.edit.await_args.args[0], "⏹ Сейчас ничего не играет.")
        self.get_token.return_value = None
        await self.run_handler()
        self.assertEqual(self.msg.edit.await_args.args[0], "❌ Не получил access token.")
        self.get.assert_called_once()

    async def test_lastfm_text_fallback_and_html_escaping(self):
        self.msg.command = ["lastfm"]
        self.get.side_effect = [lastfm_result(), requests.Timeout()]
        self.client.send_photo.side_effect = RuntimeError("unavailable image")
        with patch("builtins.print") as log:
            await self.run_handler()
        log.assert_called_once_with("Cover upload failed (Last.fm): RuntimeError")
        text = self.client.edit_message_text.await_args.kwargs["text"]
        self.assertIn("A &amp; B — &lt;Title&gt;", text)
        self.assertNotIn("last.fm", text.lower())
        self.assertIn('https://open.spotify.com/search/A%20%26%20B%20%3CTitle%3E', text)
        self.assertIn("https://music.youtube.com/search?q=A+%26+B+%3CTitle%3E", text)
        self.msg.delete.assert_not_called()

    async def test_np_links_matching_spotify_album_after_idle_playback(self):
        self.msg.command = ["np"]
        self.config.LIBREFM_USERNAME = "listener"
        self.config.NOW_PLAYING_PROVIDERS = ("spotify", "librefm")
        song = {
            "artists": [{"name": "A & B"}], "name": "Song", "album": {"name": "Record"},
            "external_urls": {"spotify": "https://open.spotify.com/track/record"},
        }
        single = dict(song, album={"name": "Single"}, external_urls={"spotify": "https://open.spotify.com/track/single"})
        self.get.side_effect = [
            response(status=204), librefm_result(), response({"tracks": {"items": [single, song]}}),
            response({"results": []}), response({"data": []}),
        ]
        await self.run_handler()
        self.get_token.assert_awaited_once()
        search = self.get.call_args_list[2]
        self.assertEqual(search.args[0], "https://api.spotify.com/v1/search")
        self.assertEqual(search.kwargs["headers"], {"Authorization": "Bearer token"})
        text = self.client.edit_message_text.await_args.kwargs["text"]
        self.assertIn('<b>Spotify:</b> <a href="https://open.spotify.com/track/record">слушать</a>', text)
        self.assertNotIn("libre.fm", text.lower())

    async def test_lastfm_cover_uses_spotify_link_only_for_matching_recording(self):
        self.msg.command = ["lastfm"]
        song = {
            "artists": [{"name": "A & B"}], "name": "<Title>",
            "external_urls": {"spotify": "https://open.spotify.com/track/id"},
        }
        for item, expected in (
            (song, "track/id"),
            (dict(song, name="Title (Live)"), "search/"),
            (dict(song, artists=[{"name": "Other"}]), "search/"),
        ):
            self.get.side_effect = [lastfm_result(), response({"tracks": {"items": [item]}})]
            self.client.send_photo.reset_mock()
            await self.run_handler()
            caption = self.client.send_photo.await_args.kwargs["caption"]
            self.assertIn(f'https://open.spotify.com/{expected}', caption)
            self.assertNotIn("last.fm", caption.lower())
