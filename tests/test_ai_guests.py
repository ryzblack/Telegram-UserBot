import asyncio
import json
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

from tests.stubs import install_pyrogram_stubs

install_pyrogram_stubs()

from modules import ai
from services import ai_access, antigravity
from services.ai_guests import ChatGate, GuestStore, day_bounds
from services.ai_memory import Memory


def person(uid, name):
    return NS(id=uid, username=name, first_name="Без ника", is_bot=False)


def message(mid, user, text, target=None, chat=-100):
    return NS(id=mid, from_user=user, text=text, chat=NS(id=chat, title="Друзья"),
              caption=None, reply_to_message_id=target, sender_chat=None, media=None,
              reply_to_message=NS(id=target, text="Ответ Gemini") if target else None,
              message_thread_id=7, edit=AsyncMock(), delete=AsyncMock())


class GuestTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.owner = person(1, "boss")
        self.friend = person(2, "alice")
        self.client = AsyncMock()
        self.client.me = self.owner
        self.client.get_users.return_value = self.friend
        self.sent = []
        self.client.send_message.side_effect = self.outgoing
        self.api = AsyncMock(return_value={"text": "Результат", "tokens": 42, "model": "Gemini"})
        self.memory = Memory(Path(temp.name) / "db")
        self.store = GuestStore(self.memory)
        patches = patch.multiple(ai, memory=self.memory, request=self.api, EXCHANGE=temp.name)
        patches.start()
        self.addCleanup(patches.stop)

    def outgoing(self, chat, text, **kwargs):
        result = message(100 + len(self.sent), self.owner, text, kwargs.get("reply_to_message_id"), chat)
        self.sent.append(result)
        return result

    async def command(self, cmd, mid=None, chat=-100):
        if mid is None:
            self.next_id = getattr(self, "next_id", 1000) + 1
            mid = self.next_id
        msg = message(mid, self.owner, ".ai " + cmd, chat=chat)
        await ai.ai_handler(self.client, msg)
        return msg.edit.call_args.args[0]

    async def start(self):
        await self.command("guests on")
        await self.command("allow @alice")
        await self.command("Объясни Linux", mid=10)
        self.api.reset_mock()

    async def guest(self, text="Почему?", target=10, user=None, chat=-100, wait=True):
        msg = message(77, user or self.friend, text, target, chat)
        await ai.guest_handler(self.client, msg)
        if wait and ai_access.jobs:
            await asyncio.gather(*(j.task for j in list(ai_access.jobs.values())), return_exceptions=True)
            await asyncio.sleep(0)
        msg.edit.assert_not_awaited()
        return msg

    async def test_allow_all_persists_and_requires_owner_dialog(self):
        self.assertIn("всем", await self.command("allow all", chat=1))
        cfg = Memory(self.memory.path).settings()
        self.assertTrue(cfg.guests and cfg.guest_allow_all)
        await self.guest(target=None)
        await self.guest(target=999)
        self.api.assert_not_awaited()
        await self.command("Общий вопрос", mid=10)
        self.api.reset_mock()
        await self.guest(user=person(41, "bob"))
        self.api.assert_awaited_once()
        self.assertIn("Общий вопрос", self.api.call_args.kwargs["prompt"])
        self.assertIn("@bob", await self.command("guests stats"))
        self.assertNotIn("@bob", await self.command("users"))
        await self.command("guests disable")
        await self.guest(user=person(42, "mike"))
        self.api.assert_awaited_once()

    async def test_deny_all_preserves_explicit_permissions(self):
        await self.start()
        await self.command("allow all")
        await self.command("deny 5")
        await self.guest(user=person(5, "blocked"))
        self.api.assert_not_awaited()
        await self.guest(user=person(3, "bob"))
        await self.guest(user=person(4, "john"))
        await self.command("allow 4")
        await self.command("deny all")
        self.api.reset_mock()
        await self.guest(user=person(3, "bob"))
        self.api.assert_not_awaited()
        await self.guest()
        await self.guest(user=person(4, "john"))
        self.assertEqual(self.api.await_count, 2)
        await self.command("allow all")
        await self.guest(user=person(5, "blocked"))
        self.assertEqual(self.api.await_count, 2)

    async def test_public_limits_and_off(self):
        await self.command("allow all")
        await self.command("Привет", mid=10)
        await self.command("limit 2 1")
        self.api.reset_mock()
        await self.guest()
        await self.guest()
        self.api.assert_awaited_once()
        self.assertIn("лимит", self.sent[-1].text)
        await self.command("guests off")
        await self.command("guests on")
        self.assertFalse(self.memory.settings().guest_allow_all)

    async def test_deny_all_cancels_public_request(self):
        await self.start()
        await self.command("allow all")
        async with ai.gate(-100).turn():
            await self.guest(user=person(3, "bob"), wait=False)
            task = ai_access.jobs[3].task
            await self.command("deny all")
            await asyncio.gather(task, return_exceptions=True)
            self.assertTrue(task.cancelled())
        self.api.assert_not_awaited()

    async def test_shared_history_and_nickname_change(self):
        await self.command("личный запрос", mid=5)
        await self.command("system Только по делу")
        await self.start()
        await self.guest()
        params = self.api.call_args.kwargs
        self.assertTrue(params["guest"])
        self.assertEqual(params["effort"], "low")
        self.assertEqual(params["system"], "Только по делу")
        for value in ("@boss", "@alice", "Linux", "Ответ Gemini"):
            self.assertIn(value, params["prompt"])
        self.assertNotIn("личный запрос", params["prompt"])
        self.assertEqual(self.sent[0].reply_to_message_id, 77)
        self.assertIn("@alice", self.sent[0].edit.call_args.args[0])
        self.friend.username = "new_name"
        await self.guest("уточни", target=100)
        self.assertIn("@new_name", self.api.call_args.kwargs["prompt"])
        await self.command("продолжай", mid=12)
        for value in ("@alice", "Почему?", "@new_name", "уточни"):
            self.assertIn(value, self.api.call_args.kwargs["prompt"])
        self.assertIn("2 запросов · ⚡ 84", await self.command("guests stats"))

    async def test_global_invite_but_no_cross_chat_access(self):
        await self.start()
        await self.guest(chat=2)
        await self.guest(user=person(99, "alice"))
        await self.guest(target=None)
        await self.guest(".ai reset")
        await self.guest("!ai auth")
        await self.guest("меню", target=777)
        self.assertFalse(self.sent)
        self.api.assert_not_awaited()
        await self.command("другой чат", mid=10, chat=2)
        await self.guest(chat=2)
        self.assertIn("другой чат", self.api.call_args.kwargs["prompt"])
        self.assertNotIn("Linux", self.api.call_args.kwargs["prompt"])
        await self.command("guests disable", chat=2)
        self.api.reset_mock()
        await self.guest(chat=2)
        self.api.assert_not_awaited()

    async def test_guests_do_not_extend_session_or_revive_old_answers(self):
        with patch("time.time", return_value=100000):
            await self.start()
        with patch("time.time", return_value=105300):
            await self.guest()
        with patch("time.time", return_value=105401):
            await self.guest(target=100)
            self.assertIn("завершён", self.sent[-1].text)
            self.assertEqual(self.api.await_count, 1)
            await self.command("новый", mid=11)
            self.assertNotIn("Почему?", self.api.call_args.kwargs["prompt"])
            await self.guest(target=10)
            await self.command("clear")
            await self.guest(target=11)
            self.assertEqual(self.api.await_count, 2)

    async def test_quota_muting_and_logs(self):
        await self.start()
        await self.command("limit 2 1")
        await self.guest()
        await self.guest()
        self.assertIn("лимит", self.sent[-1].text)
        await self.guest(".ai me", target=None)
        self.assertIn("1/1", self.sent[-1].text)
        await self.command("limit 2 reset")
        await self.guest()
        self.assertEqual(self.api.await_count, 2)
        await self.command("mute 2 30m")
        await self.guest()
        self.assertEqual(self.api.await_count, 2)
        self.assertIn("Избранном", await self.command("logs"))
        log = await self.command("logs", chat=1)
        self.assertIn("@alice", log)
        self.assertNotIn("Почему", log)
        await self.command("deny 2")
        await self.guest()
        self.assertEqual(self.api.await_count, 2)

    async def test_failed_request_not_charged_and_spam(self):
        await self.start()
        self.api.side_effect = RuntimeError("PRIVATE")
        with self.assertLogs("services.ai_access", level="WARNING"):
            await self.guest()
        self.assertIn("0/20", await self.command("user 2"))
        for i in range(10):
            await self.guest("нарисуй город")
        self.assertEqual(self.sent[-1].chat.id, "me")
        self.assertIn("15 минут", self.sent[-1].text)
        self.assertIn("Блокировка", await self.command("user 2"))
        self.assertEqual(self.api.await_count, 1)

    async def test_queued_requests_revoked(self):
        await self.start()
        await self.command("allow 3")
        started = asyncio.Event()
        async def hold(*args, **kwargs):
            started.set()
            await asyncio.Event().wait()
        self.api.side_effect = hold
        await self.guest(wait=False)
        await asyncio.wait_for(started.wait(), 2)
        await self.guest(user=person(3, "bob"), wait=False)
        tasks = [j.task for j in ai_access.jobs.values()]
        self.assertEqual(len(tasks), 2)
        await asyncio.sleep(0)
        self.assertTrue(all(not task.done() for task in tasks))
        await self.command("guests off")
        await asyncio.wait_for(asyncio.gather(*tasks, return_exceptions=True), 2)
        self.api.assert_awaited_once()
        self.sent[0].edit.assert_not_awaited()
        self.sent[0].delete.assert_awaited_once()
        self.assertEqual(len(self.sent), 1)

    async def test_guest_media_and_commands(self):
        await self.start()
        for mime, size in (("application/pdf", 100), ("image/jpeg", 11 * 1024**2)):
            msg = message(77, self.friend, "", 10)
            msg.media = "document"
            msg.photo = msg.sticker = None
            msg.document = NS(mime_type=mime, file_size=size)
            await ai.guest_handler(self.client, msg)
        await self.guest("x" * 2001)
        await self.guest("/imagine city")
        self.api.assert_not_awaited()
        self.client.download_media.assert_not_awaited()

    async def test_reply_grant_and_guest_photo(self):
        from PIL import Image

        await self.command("guests on")
        msg = message(3, self.owner, ".ai allow", 2)
        msg.reply_to_message.from_user = self.friend
        await ai.ai_handler(self.client, msg)
        self.assertIn("@alice", await self.command("users"))
        await self.command("начало", mid=10)
        await self.command("guests model Gemini Helium")
        await self.command("guests mode high")
        photo = message(45, self.friend, None, 10)
        photo.media = "photo"
        photo.photo = NS(file_size=200)
        photo.caption = "Что здесь?"
        photo.from_user.first_name = "Аня"
        photo.from_user.username = None

        def download(source, file_name):
            Image.new("RGB", (4, 4), "red").save(file_name)
            return file_name

        self.client.download_media.side_effect = download
        await ai.guest_handler(self.client, photo)
        await ai_access.jobs[2].task
        self.client.download_media.assert_awaited_once()
        self.assertIs(self.client.download_media.call_args.args[0], photo)
        params = self.api.call_args.kwargs
        self.assertEqual(params["model"], "Gemini Helium")
        self.assertEqual(params["effort"], "high")
        self.assertIn("input.jpg", params["prompt"])
        self.assertIn("Аня", params["prompt"])
        self.assertFalse(Path(params["work"]).exists())

    async def test_off_by_default_and_global_limit_after_restart(self):
        await self.command("allow 2")
        await self.command("личное", mid=9)
        await self.guest()
        self.assertFalse(self.sent)
        await self.start()
        await self.command("guests limit 1")
        await self.command("allow 3")
        await self.guest()
        with patch.object(ai, "memory", Memory(self.memory.path)):
            await self.guest(user=person(3, "bob"))
            self.assertIn("Общий лимит", self.sent[-1].text)
            await self.command("guests off")
            await self.command("guests on")
            await self.guest()
            self.assertIn("завершён", self.sent[-1].text)
        self.api.assert_awaited_once()

    async def test_queue_and_simultaneous_user_limits(self):
        await self.start()
        for uid in range(3, 7):
            await self.command(f"allow {uid}")
        started, release = asyncio.Event(), asyncio.Event()

        async def hold(*args, **kwargs):
            started.set()
            await release.wait()
            return {"model": "Gemini", "text": "OK"}

        self.api.side_effect = hold
        await self.guest(wait=False)
        await asyncio.wait_for(started.wait(), 2)
        await self.guest(wait=False)
        self.assertIn("Предыдущий", self.sent[-1].text)
        for uid in range(3, 7):
            await self.guest(user=person(uid, f"user{uid}"), wait=False)
        self.assertIn("Очередь заполнена", self.sent[-1].text)
        self.assertEqual(len(ai_access.jobs), 4)
        release.set()
        await asyncio.wait_for(asyncio.gather(*(j.task for j in ai_access.jobs.values())), 4)
        self.assertEqual(self.api.await_count, 4)

    async def test_no_default_cooldown(self):
        await self.start()
        await self.guest("Первый")
        await self.guest("Второй", target=100)
        self.assertEqual(self.api.await_count, 2)
        turn = json.loads(self.api.call_args.kwargs["prompt"].split("Current user:\n")[-1])
        self.assertEqual(turn["nickname"], "@alice")
        self.assertEqual(turn["message"], "Второй")
        self.assertEqual(turn["reply_to"]["author"], "Gemini")

    async def test_legacy_cooldown_reset_once(self):
        await self.start()
        with closing(self.memory.connect()) as db, db:
            db.execute("UPDATE guests SET cooldown=15, last=123")
            db.execute("PRAGMA user_version=0")
        with patch.object(ai, "memory", Memory(self.memory.path)):
            self.assertIn("Интервал: 0 сек.", await self.command("user 2"))
            await self.command("cooldown 2 30")
        with patch.object(ai, "memory", Memory(self.memory.path)):
            self.assertIn("Интервал: 30 сек.", await self.command("user 2"))

    async def test_unmute_and_cooldown(self):
        await self.start()
        await self.command("cooldown 2 15")
        await self.command("mute 2 2h")
        await self.guest()
        self.api.assert_not_awaited()
        await self.command("unmute 2")
        await self.guest()
        await self.guest()
        self.assertIn("Подожди", self.sent[-1].text)
        self.api.assert_awaited_once()

    async def test_owner_priority(self):
        gate, order = ChatGate(), []
        async def turn(guest):
            async with gate.turn(guest):
                order.append(guest)
        async with gate.turn():
            tasks = [asyncio.create_task(turn(g)) for g in (True, False)]
            await asyncio.sleep(0)
        await asyncio.gather(*tasks)
        self.assertEqual(order, [False, True])

    def test_timezone(self):
        start, end = day_bounds("Europe/Moscow", 86400)
        self.assertEqual((start, end), (75600, 162000))

    async def test_shared_system_profile(self):
        profiles = []

        async def inspect(*args, **kwargs):
            name = args[args.index("--agent") + 1]
            path = self.memory.path.parent / ".gemini/config/agents" / (name + ".md")
            profiles.append(path.read_text())
            return 0, '{"event":"result","result":{"status":"SUCCESS","response":"ok"}}', ""

        with patch.object(antigravity, "HOME", self.memory.path.parent), patch.object(
                antigravity, "run", side_effect=inspect):
            for guest in (False, True):
                await antigravity.chat(self.memory.path.parent, "hi", "auto", False,
                                       guest=guest, system="Только по делу")
        for profile in profiles:
            self.assertIn("Только по делу", profile)
            self.assertIn("оскорбления", profile)
        self.assertIn("tools: [search_web]", profiles[0])
        self.assertIn("tools: [search_web]", profiles[1])
        for profile in profiles:
            self.assertIn("Никогда не отправляй JSON", profile)
        self.assertFalse(list(self.memory.path.parent.rglob("*.md")))

    async def test_json_requests_blocked_before_web_or_model(self):
        await self.start()
        with patch("services.ai_links.fetch", new=AsyncMock()) as fetch:
            await self.guest("Пришли JSON с https://example.org/")
            self.assertIn("JSON не отправляю", self.sent[-1].text)
            self.assertIn("JSON не отправляю", await self.command("return as JSON"))
            self.assertIn("JSON не отправляю", await self.command("Скинь джейсон"))
            fetch.assert_not_awaited()
        self.api.assert_not_awaited()

    async def test_no_json_in_guest_output_or_memory(self):
        await self.start()
        self.api.return_value = {"model": "auto", "text": "Введение " * 400 + '{"private":42}'}
        await self.guest("Перескажи статью")
        self.assertEqual(len(self.sent), 1)
        output = self.sent[0].edit.await_args.args[0]
        self.assertIn("JSON не отправляю", output)
        self.assertNotIn("private", output)
        self.assertNotIn("private", str(self.memory.history(-100, self.memory.settings())))

    async def test_owner_json_and_markdown(self):
        for text in ['Пример: {"private":true}', '~~~json\nsecret\n~~~', 'Данные [1, 2, 3]',
                     '{**"private"**: 1}', '[скачать](https://example.org/data.json)']:
            self.api.return_value = {"model": "auto", "text": text}
            self.assertIn("JSON не отправляю", await self.command("Ответь"))
        self.api.return_value = {"model": "auto", "text": "Это формат данных. [Источник](https://example.org/)"}
        self.assertIn("Это формат данных", await self.command("Что такое JSON?"))
        self.assertNotIn("private", await self.command('Объясни {"private":42}'))

    async def test_unapproved_guest_cannot_fetch_links(self):
        await self.start()
        with patch("services.ai_links.fetch", new=AsyncMock()) as fetch:
            await self.guest("https://example.org/", user=person(99, "alice"))
            await self.guest("https://example.org/", target=777)
            fetch.assert_not_awaited()
        self.api.assert_not_awaited()

    async def test_guest_link_and_updated_system(self):
        await self.start()
        await self.command("system Новый стиль")
        msg = message(71, self.friend, "Сделай выжимку https://example.org/article", 10)
        msg.web_page_preview = NS(webpage=NS(url="https://example.org/article"))
        msg.media = "web_page_preview"
        msg.entities = [NS(url="https://example.org/article")]
        with patch("services.ai_links.fetch", new=AsyncMock(return_value="Статья")) as fetch:
            await ai.guest_handler(self.client, msg)
            await ai_access.jobs[2].task
            fetch.assert_awaited_once_with("https://example.org/article")
        params = self.api.call_args.kwargs
        self.assertIn("Статья", params["prompt"])
        self.assertIn("https://example.org/article", params["prompt"])
        self.assertEqual(params["system"], "Новый стиль")
        self.assertNotIn("Новый стиль", params["prompt"])
        self.assertNotIn("Статья", str(self.memory.history(-100, self.memory.settings())))

    async def test_owner_screenshot(self):
        async def send_photo(chat, path, **kwargs):
            self.assertEqual(Path(path).read_bytes(), b"photo")
            return NS(id=102)

        self.client.send_photo.side_effect = send_photo
        with patch.object(ai, "screenshot", new=AsyncMock(return_value=b"photo")) as shot:
            await self.command("Сделай скриншот сайта https://example.org/")
            shot.assert_awaited_once_with("https://example.org/")
        self.api.assert_not_awaited()
        self.client.send_photo.assert_awaited_once()
        self.assertFalse(Path(self.client.send_photo.await_args.args[1]).exists())
        self.assertEqual(self.memory.kind(-100, 102), "answer")

    async def test_screenshot_requires_current_owner_url(self):
        await self.start()
        with patch.object(ai, "screenshot", new=AsyncMock()) as shot:
            await self.guest("Сделай скрин https://guest.example/")
            msg = message(72, self.owner, ".ai screenshot", 77)
            msg.reply_to_message.text = "https://guest.example/"
            await ai.ai_handler(self.client, msg)
            self.assertIn("одну ссылку", msg.edit.await_args.args[0])
            await self.command("скрин https://one.example/ https://two.example/")
            shot.assert_not_awaited()

    async def test_only_current_authorized_links(self):
        await self.start()
        with patch("services.ai_links.fetch", new=AsyncMock(return_value="Статья")) as fetch:
            await self.guest("Открой https://guest.example/")
            msg = message(72, self.owner, ".ai Прочитай https://owner.example/", 77)
            msg.reply_to_message.text = "https://quoted.example/"
            msg.entities = [NS(url="https://hidden.example/")]
            msg.web_page_preview = NS(webpage=NS(url="https://preview.example/"))
            await ai.ai_handler(self.client, msg)
            self.assertIn("Статья", self.api.call_args.kwargs["prompt"])
            self.assertFalse(self.api.call_args.kwargs["guest"])
            await self.command("Продолжай", mid=73)
            self.assertNotIn("Статья", self.api.call_args.kwargs["prompt"])
            self.assertEqual([call.args[0] for call in fetch.await_args_list],
                             ["https://guest.example/", "https://owner.example/", "https://hidden.example/"])

    async def test_no_web_for_forwarded_or_spoofed_owner(self):
        with patch("services.ai_links.fetch", new=AsyncMock()) as fetch:
            msg = message(72, self.owner, ".ai https://example.org/")
            msg.forward_origin = NS()
            await ai.ai_handler(self.client, msg)
            msg.forward_origin = None
            msg.from_user = person(2, "boss")
            await ai.ai_handler(self.client, msg)
            fetch.assert_not_awaited()
            self.api.assert_not_awaited()

    async def test_cli_profile(self):
        output = json.dumps({"event":"result","result":{"status":"SUCCESS","response":"ok"}})
        with patch.object(antigravity, "HOME", self.memory.path.parent), patch.object(
            antigravity, "run", return_value=(0, output, "")) as run:
            await antigravity.chat(self.memory.path.parent, "hi", "auto", False, guest=True)
            args = run.call_args.args
            self.assertTrue(args[args.index("--agent") + 1].startswith("userbot-"))
            self.assertIn("command(*)", args[args.index("--settings")+1])
            with self.assertRaises(antigravity.AIError):
                await antigravity.chat(self.memory.path.parent, "hi", "auto", True, guest=True)
