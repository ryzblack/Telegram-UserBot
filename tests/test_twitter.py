import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from tests.stubs import install_pyrogram_stubs

install_pyrogram_stubs()

from modules import twitter
from services import x_media


PHOTO = {"type": "photo", "url": "https://pbs.twimg.com/media/a.jpg?name=orig"}
VIDEO = {"type": "video", "url": "https://video.twimg.com/b.mp4"}


def response(data=None, status=200, content_type="image/jpeg"):
    result = MagicMock(status=status, content_type=content_type)
    result.__aenter__.return_value = result
    result.json = AsyncMock(return_value=data)
    result.content.iter_chunked.return_value.__aiter__.return_value = [b"chunk", b"2"]
    return result


class TwitterTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.client = AsyncMock()
        self.msg = SimpleNamespace(
            command=["x", "link"], text="!x https://x.com/user/status/123/photo/1?s=20",
            reply_to_message=None, chat=SimpleNamespace(id=1), message_thread_id=7,
            edit=AsyncMock(), delete=AsyncMock(),
        )

    def test_links(self):
        msg = self.msg
        self.assertEqual(twitter.post_id_from_message(msg), "123")
        msg.command, msg.text = ["x"], ".x"
        msg.reply_to_message = SimpleNamespace(caption="Фото (mobile.twitter.com/i/web/status/456).")
        self.assertEqual(twitter.post_id_from_message(msg), "456")
        msg.quote = SimpleNamespace(text="https://www.x.com/i/status/789")
        self.assertEqual(twitter.post_id_from_message(msg), "789")
        msg.quote = None
        msg.reply_to_message = SimpleNamespace(entities=[SimpleNamespace(url="https://twitter.com/a/status/99")])
        self.assertEqual(twitter.post_id_from_message(msg), "99")

    async def test_invalid_input_never_contacts_service(self):
        with patch.object(twitter.aiohttp, "ClientSession") as session:
            for value in ("badx.com/a/status/1", "https://evil.com/x.com/a/status/2",
                          "x.com/a/status/3bad", "x.com/a", "twitter.com.evil/a/status/4"):
                self.msg.text = ".x " + value
                await twitter.twitter_handler(self.client, self.msg)
            session.assert_not_called()

    async def run_handler(self, *responses):
        session = MagicMock()
        session.__aenter__.return_value = session
        session.get.side_effect = responses
        with patch.object(twitter.aiohttp, "ClientSession", return_value=session):
            await twitter.twitter_handler(self.client, self.msg)
        return session

    async def test_album_order_thread_and_cleanup(self):
        tweet = {"media": {"all": [PHOTO, VIDEO, PHOTO], "photos": [PHOTO, PHOTO]}}
        session = await self.run_handler(
            response({"code": 200, "tweet": tweet}), response(), response(content_type="video/mp4"), response()
        )
        self.assertEqual(session.get.call_count, 4)
        kwargs = self.client.send_media_group.await_args.kwargs
        self.assertEqual(kwargs["message_thread_id"], 7)
        album = kwargs["media"]
        self.assertEqual([type(item) for item in album], [
            twitter.InputMediaPhoto, twitter.InputMediaVideo, twitter.InputMediaPhoto
        ])
        self.assertIn("https://x.com/i/status/123", album[0].caption)
        self.assertFalse(album[1].caption)
        self.assertFalse(Path(album[0].media).parent.exists())
        self.msg.delete.assert_awaited_once()

    async def test_single_media_and_quoted_post(self):
        for kind, method in [("photo", "photo"), ("video", "video"), ("gif", "animation")]:
            item = PHOTO if kind == "photo" else dict(VIDEO, type=kind)
            media = {"photos" if kind == "photo" else "videos": [item]}
            tweet = {"quote": {"media": media}}
            await self.run_handler(response({"code": 200, "tweet": tweet}), response(content_type="application/octet-stream"))
            sender = getattr(self.client, "send_" + method)
            sender.assert_awaited_once()
            self.assertFalse(Path(sender.await_args.kwargs[method]).exists())

    async def test_errors(self):
        for reply, message in [
            (response(status=429), "Повторите позже"),
            (response({"code": 401}), "закрыт"),
            (response(status=404), "удалён"),
            (response({"code": 200, "tweet": {}}), "нет фото"),
            (response({"code": 200, "tweet": {"media": {"all": [dict(PHOTO, url="https://pbs.twimg.com.evil/a")]}}}),
             "Недопустимая"),
        ]:
            session = await self.run_handler(reply)
            self.assertIn(message, self.msg.edit.await_args.args[0])
            session.get.assert_called_once()
            self.msg.delete.assert_not_called()

    async def test_cleanup_on_partial_download_and_upload_errors(self):
        post = {"code": 200, "tweet": {"media": {"all": [PHOTO]}}}
        with patch.object(x_media, "download_file", wraps=x_media.download_file) as download:
            with patch.object(x_media, "MAX_FILE_BYTES", 5):
                await self.run_handler(response(post), response())
            self.client.send_photo.assert_not_awaited()
            self.assertFalse(download.call_args.args[2].parent.exists())
            self.client.send_photo.side_effect = RuntimeError("upload failed")
            await self.run_handler(response(post), response())
            self.client.send_photo.assert_awaited_once()
            self.assertFalse(download.call_args.args[2].parent.exists())
            self.msg.delete.assert_not_called()
