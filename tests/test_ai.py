import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from tests.stubs import install_pyrogram_stubs

install_pyrogram_stubs()

from modules import ai
from services import antigravity as agy
from services.ai_memory import Memory, Settings, trim


class MemoryTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Memory(Path(temp.name) / "db")

    def test_persistence_timeout_and_chat_isolation(self):
        store = self.store
        self.assertEqual(store.settings(), Settings())
        store.set("system", "Привет")
        self.assertEqual(Memory(store.path).settings().system, "Привет")
        with patch("services.ai_memory.time.time", return_value=100):
            for chat in [1, 2]:
                store.save(chat, [], "Q", "A", 40000)
        with patch("services.ai_memory.time.time", return_value=5500):
            self.assertTrue(store.history(1, Settings()))
        with patch("services.ai_memory.time.time", return_value=5501):
            self.assertFalse(store.history(1, Settings()))
            self.assertTrue(store.history(2, Settings(pause=0)))
        self.assertFalse(store.history(1, Settings(pause=0)))
        store.clear(2)
        self.assertEqual(store.settings().system, "Привет")
        self.assertFalse(store.history(2, Settings(pause=0)))

    def test_token_budget_preserves_complete_newest_turns(self):
        self.assertEqual(trim(["older " * 100, "latest"], 5), ["latest"])
        self.assertEqual(trim(["one very long message"], 1), [])

    def test_legacy_modes(self):
        for style, effort in (("normal", "medium"), ("concise", "low"), ("detailed", "high")):
            self.store.set("mode", style)
            self.assertEqual(self.store.settings().mode, effort)

    def test_validation(self):
        for name, value in [("model", "--mode"), ("memory", "0"), ("pause", "nan"),
                            ("pause", "-1"), ("pause", "inf"), ("mode", "invalid")]:
            with self.assertRaises(agy.AIError):
                ai.preference(name, value)
        self.assertEqual(ai.preference("system", "clear"), "")
        self.assertEqual(ai.preference("pause", "0"), 0)


class PluginTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Memory(Path(temp.name) / "db")
        self.request = AsyncMock(return_value={"text": "<reply>&", "model": "auto"})
        self.client = AsyncMock()
        self.client.search_messages = MagicMock()
        self.client.send_message.return_value = SimpleNamespace(id=30)
        self.client.send_photo.return_value = SimpleNamespace(id=31)
        self.client.me = SimpleNamespace(id=1)
        self.msg = SimpleNamespace(
            id=10, from_user=self.client.me, chat=SimpleNamespace(id=1), reply_to_message=None, message_thread_id=7,
            edit=AsyncMock(), delete=AsyncMock(),
        )
        patches = patch.multiple(ai, memory=self.store, request=self.request, EXCHANGE=temp.name)
        patches.start()
        self.addCleanup(patches.stop)

    async def send(self, command):
        self.msg.text = command
        await ai.ai_handler(self.client, self.msg)
        return self.msg.edit.call_args.args[0]

    async def test_cleanup_service_messages_without_triggering_replies(self):
        await self.send(".ai clear")
        self.assertEqual(self.store.kind(1, 10), "service")
        await self.reply(10, "просто комментарий")
        self.assertIsNone(self.store.kind(1, 11))
        self.request.assert_not_awaited()
        self.msg.id = 12
        self.client.get_messages.return_value = [
            SimpleNamespace(id=10, chat=self.msg.chat, from_user=self.client.me, message_thread_id=7)
        ]
        self.client.delete_messages.return_value = 1
        await self.send(".ai clean")
        self.client.delete_messages.assert_awaited_once_with(1, [10], revoke=True)
        self.assertIsNone(self.store.kind(1, 10))

    async def test_clean_confirmation_expires(self):
        with patch.object(ai.ai_access.asyncio, "sleep", new=AsyncMock()) as delay:
            await self.send(".ai clean")
            await asyncio.gather(*ai.ai_access.timers)
        delay.assert_awaited_once_with(10)
        self.msg.delete.assert_awaited_once()
        self.assertIsNone(self.store.kind(1, self.msg.id))

    async def test_clean_untracked_reports(self):
        report = (
            "✅ 👥 Управление гостями · 🟢 вкл.\n"
            "👤 Пользователей: 7 · 💬 Диалогов: 0\n"
            "📊 Сегодня: 54/1000 · ⚡ 406799 ток.\n"
            "🚫 Запрещённых чатов: 0 · Здесь: вкл.\n"
            "🤖 gemini-helium-medium Gemini Helium (Medium) · low\n"
            "По умолчанию: 20/сутки, 15 сек., 2000 символов, 10 МБ\n"
            "Пауза: 1.5 ч. · Europe/Moscow"
        )
        quota = ("📊 Остаток квоты Antigravity\n\nGemini Models\n⏳ 5 часов · 78%\n"
                 "   ↳ сброс через 2 ч. 35 мин.\n📅 Неделя · 64%\n   ↳ время сброса неизвестно")
        self.msg.date = ai.datetime.fromtimestamp(10000, ai.timezone.utc)

        def item(mid, text, author=1, topic=7, age=10, forwarded=False):
            return SimpleNamespace(id=mid, text=text, chat=self.msg.chat, from_user=SimpleNamespace(id=author),
                                   message_thread_id=topic, forward_origin=forwarded,
                                   date=ai.datetime.fromtimestamp(10000 - age, ai.timezone.utc))

        history = [item(1, report), item(2, quota), item(3, report, author=2), item(4, quota, topic=9),
                   item(5, quota, age=3601), item(6, report, forwarded=True), item(7, report + "\nобсудим?"),
                   item(8, "📊 Остаток квоты Antigravity\nЧто это?"), item(9, report)]

        async def search(chat, query, from_user):
            for entry in history:
                if query in entry.text:
                    yield entry

        async def messages(chat, ids, replies):
            return [item(9, "Теперь обычное сообщение") if m.id == 9 else m for m in history if m.id in ids]

        self.client.search_messages = search
        self.client.get_messages.side_effect = messages
        self.client.delete_messages.return_value = 2
        await self.send(".ai clean 1h")
        self.client.delete_messages.assert_awaited_once_with(1, [1, 2], revoke=True)

    async def test_clean_search_failure_still_deletes_tracked_messages(self):
        self.store.mark(1, 3, "service")
        self.client.search_messages.side_effect = RuntimeError("private")
        self.client.get_messages.return_value = [
            SimpleNamespace(id=3, chat=self.msg.chat, from_user=self.client.me, message_thread_id=7)
        ]
        self.client.delete_messages.return_value = 1
        with self.assertLogs(ai.logger, level="WARNING"):
            result = await self.send(".ai clean")
        self.assertIn("старые отчёты", result)
        self.assertNotIn("private", result)
        self.client.delete_messages.assert_awaited_once_with(1, [3], revoke=True)

    def test_old_guest_reports(self):
        for text in (
            "📊 Сегодня\n@alice · 5 запросов · ⚡ 1000",
            "📋 Последние запросы\n21.12 14:02 @alice (42) · Чат (-100) · ok · ⚡ 52",
            "👤 @alice\n🟢 Доступ разрешён\n📊 Использовано: 7/20\n⚡ Осталось: 13"
            "\n⏳ Интервал: 15 сек.\n🔄 Обновление через 1 ч. 35 мин.",
        ):
            self.assertTrue(ai.ai_cleanup.old_report(SimpleNamespace(text=text)))

    async def test_clean_hour_scope(self):
        self.msg.date = ai.datetime.fromtimestamp(10000, ai.timezone.utc)
        self.store.save(1, [], "question", "answer", 1000)
        for mid in range(1, 7):
            self.store.mark(1, mid, "answer")
        self.store.mark(1, 7, "settings")
        self.store.mark(2, 1, "answer")

        def answer(mid, age=0, topic=7, author=1, chat=1):
            return SimpleNamespace(id=mid, date=ai.datetime.fromtimestamp(10000 - age, ai.timezone.utc),
                                   chat=SimpleNamespace(id=chat), from_user=SimpleNamespace(id=author),
                                   message_thread_id=topic)

        self.client.get_messages.return_value = [
            answer(1, 3600), answer(2, 3601), answer(3, topic=8), answer(4, author=2),
            answer(5, chat=2), SimpleNamespace(id=6, empty=True), answer(7),
        ]
        self.client.delete_messages.return_value = 2
        self.assertIn("2", await self.send(".ai clean 1h"))
        self.client.delete_messages.assert_awaited_once_with(1, [1, 7], revoke=True)
        self.assertEqual(self.store.message_ids(1), [10, 5, 4, 3, 2])
        self.assertIsNone(self.store.kind(1, 7))
        self.assertEqual(self.store.kind(2, 1), "answer")
        self.assertTrue(self.store.history(1, Settings()))
        self.request.assert_not_awaited()

    async def test_clean_batches_and_partial_failure(self):
        self.msg.message_thread_id = None
        self.msg.id = 200
        for mid in range(1, 102):
            self.store.mark(1, mid, "answer")

        async def messages(chat, ids, replies):
            return [SimpleNamespace(id=mid, chat=self.msg.chat, from_user=self.client.me) for mid in ids]

        self.client.get_messages.side_effect = messages
        self.client.delete_messages.side_effect = [100, RuntimeError("private")]
        with self.assertLogs(ai.logger, level="WARNING"):
            result = await self.send(".ai clean")
        self.assertIn("100", result)
        self.assertNotIn("private", result)
        self.assertEqual(self.store.message_ids(1), [200, 1])

    async def test_clean_rechecks_partial_delete(self):
        for mid in (1, 2):
            self.store.mark(1, mid, "answer")
        answers = [SimpleNamespace(id=mid, chat=self.msg.chat, from_user=self.client.me,
                                   message_thread_id=7) for mid in (1, 2)]
        self.client.get_messages.side_effect = [answers, [SimpleNamespace(id=1, empty=True), answers[1]]]
        self.client.delete_messages.return_value = 1
        self.assertIn("Не удалось подтвердить", await self.send(".ai clean"))
        self.assertEqual(self.store.message_ids(1), [10, 2])

    async def test_clean_rejects_bad_duration_and_forward(self):
        self.store.mark(1, 1, "answer")
        for value in ("0h", "1", "-1h", "all", "1h extra"):
            self.assertIn("период", await self.send(".ai clean " + value))
        self.msg.forward_origin = SimpleNamespace()
        await self.send(".ai clean")
        self.client.get_messages.assert_not_awaited()
        self.client.delete_messages.assert_not_awaited()
        self.request.assert_not_awaited()

    async def test_owner_limits(self):
        data = {"groups": [
            {"name": "Gemini", "buckets": [
                {"window": "5h", "remaining_fraction": 0.427, "reset_time": "2099-01-01T10:00:00Z"},
                {"window": "weekly", "remaining_fraction": 0},
            ]},
            {"name": "Claude & GPT", "buckets": [{"id": "3p-weekly", "remaining_fraction": 1}]},
        ]}
        payload = json.dumps({"status": "SUCCESS", "command": {"data": data}})
        with patch.object(agy, "run", return_value=(0, payload, "")) as run:
            self.request.return_value = await agy.dispatch("usage")
            run.assert_awaited_once_with("usage", "--json")
        output = await self.send(".ai limits")
        self.request.assert_awaited_once_with("usage")
        for value in ("Gemini", "Claude &amp; GPT", "5 часов", "Неделя", "42.7%", "<b>0%</b>",
                      "100%", "сброс через", "время сброса неизвестно", "нет данных"):
            self.assertIn(value, output)

    async def test_missing_fraction_and_usage_failures(self):
        payload = {"command": {"data": {"groups": [
            {"name": "Gemini", "buckets": [{"window": "weekly"}, {"window": "5h"}]}
        ]}}, "response": "Gemini\t Weekly Limit Remaining\t 0%\t\n"}
        with patch.object(agy, "run", return_value=(0, json.dumps(payload), "")):
            result = await agy.dispatch("usage")
            self.assertEqual(result["Gemini"]["weekly"][0], 0)
            self.assertIsNone(result["Gemini"]["5h"][0])
        for response, error in [((1, "", "Please sign in secret"), "ai auth"),
                                ((0, "secret", ""), "не вернул")]:
            with patch.object(agy, "run", return_value=response):
                with self.assertRaisesRegex(agy.AIError, error) as caught:
                    await agy.dispatch("usage")
                self.assertNotIn("secret", str(caught.exception))

    def test_limit_countdown(self):
        now = ai.datetime.fromisoformat("2026-12-01T00:00:00+00:00")
        self.assertEqual(ai.reset_delay("2026-12-02T03:02:01+01:00", now), "сброс через 1 д. 2 ч. 3 мин.")
        self.assertIn("неизвестно", ai.reset_delay("invalid", now))
        self.assertIn("наступил", ai.reset_delay("2026-11-30T12:00:00Z", now))

    async def test_auth_private_and_redacted(self):
        self.msg.chat.id = -100
        for action in ["auth", "callback private"]:
            self.assertNotIn("private", await self.send(".ai " + action))
        self.request.assert_not_awaited()
        self.msg.chat.id = 1
        self.request.return_value = "https://accounts.google.com/test?a=b&c=d"
        self.assertIn("a=b&amp;c=d", await self.send("!ai auth"))
        self.assertTrue(self.msg.edit.call_args.kwargs["disable_web_page_preview"])
        self.request.return_value = "OK"
        await self.send(".ai callback http://localhost:9000/?code=private")
        self.request.assert_awaited_with("callback", value="http://localhost:9000/?code=private")
        self.assertNotIn("private", str(self.msg.edit.call_args_list))

    async def test_settings_and_reply(self):
        for setting in ["model gemini-test", "memory 200", "pause 0", "system <test>", "mode high"]:
            await self.send(".ai " + setting)
        self.request.assert_not_awaited()
        self.request.return_value = {"authenticated": True, "models": "a & b"}
        menu = await self.send(".ai settings")
        for value in ["вход выполнен", "Чат и память", "&lt;test&gt;", "high", "Gemini Test"]:
            self.assertIn(value, menu)
        self.msg.reply_to_message = SimpleNamespace(text="original text")
        self.request.return_value = {"text": "<reply>&", "model": "gemini-test", "tokens": 42}
        output = await self.send("!ai")
        for value in ["&lt;reply&gt;&amp;", "<blockquote>", "5424833450521701096", "42 ток."]:
            self.assertIn(value, output)
        self.assertIn("Думаю", self.msg.edit.call_args_list[-2].args[0])
        params = self.request.call_args.kwargs
        self.assertEqual(params["model"], "Gemini Test")
        self.assertEqual(params["effort"], "high")
        self.assertIn("original text", params["prompt"])
        self.assertEqual(params["system"], "<test>")
        self.assertNotIn("<test>", params["prompt"])
        self.msg.reply_to_message = None
        await self.send(".ai follow-up")
        self.assertIn("original text", self.request.call_args.kwargs["prompt"])
        await self.send(".ai reset")
        await self.send(".ai new")
        self.assertNotIn("original text", self.request.call_args.kwargs["prompt"])
        await self.send(".ai clear")
        self.assertFalse(self.store.history(1, Settings()))

    async def reply(self, target, text):
        self.msg.id += 1
        self.msg.reply_to_message_id = target
        self.msg.text = text
        await ai.ai_reply(self.client, self.msg)
        return self.msg.edit.call_args.args[0]

    async def test_collapsed_system_prompt(self):
        self.request.return_value = {"authenticated": True, "models": ""}
        prompt = "Строка\n" * 30 + "<конец> &"
        await self.send(".ai system " + prompt)
        for command in (".ai settings", ".ai system"):
            output = await self.send(command)
            self.assertIn("<blockquote expandable>" + "Строка\n" * 30
                          + "&lt;конец&gt; &amp;</blockquote>", output)
        await self.send(".ai system clear")
        self.assertNotIn("expandable", await self.send(".ai system"))

    async def test_large_prompt_sent_separately(self):
        self.msg.reply_text = AsyncMock(return_value=SimpleNamespace(id=42))
        prompt = "🌟" * 2020
        await self.send(".ai system " + prompt)
        self.assertNotIn("🌟", await self.send(".ai system"))
        self.assertEqual(self.store.kind(1, 42), "service")
        self.msg.reply_text.assert_awaited_once_with(
            f"<blockquote expandable>{prompt}</blockquote>",
            quote=False, disable_web_page_preview=True,
        )

    async def test_menu_navigation(self):
        self.request.return_value = {"authenticated": True, "models": "model-1"}
        await self.send(".ai settings")
        self.assertIn("40 000", await self.reply(10, "2"))
        self.assertIn("Введите", await self.reply(11, "1"))
        self.assertIn("50 000", await self.reply(12, "50000"))
        self.assertIn("Настройки", await self.reply(13, "назад"))
        self.assertIn("xhigh", await self.reply(14, "3"))
        await self.reply(15, "4")
        self.assertEqual(self.store.settings().mode, "high")
        self.assertIn("model-1", await self.reply(16, "1"))

    async def test_follow_up_only_on_known_answers(self):
        await self.send(".ai вопрос")
        self.msg.reply_to_message = SimpleNamespace(text="Ответ на вопрос")
        await self.reply(10, "продолжи")
        self.assertIn("продолжи", self.request.call_args.kwargs["prompt"])
        self.assertIn("Ответ на вопрос", self.request.call_args.kwargs["prompt"])
        await self.reply(999, "личное")
        await self.reply(10, ".weather")
        self.msg.chat.id = 2
        await self.reply(10, "не тот чат")
        self.assertEqual(self.request.await_count, 2)

    async def test_quote_author(self):
        self.client.me.first_name = "Моё имя"
        self.assertIn("<b>Моё имя</b>", await self.send(".ai вопрос"))
        author = SimpleNamespace(id=2, username="alice", first_name="Аня & Ко")
        self.msg.reply_to_message = SimpleNamespace(text="текст", from_user=author)
        self.client.me.username = "boss"
        output = await self.send(".ai объясни")
        self.assertIn("<b>@boss</b>\nобъясни", output)
        self.assertIn("↪ Ответ на сообщение @alice", output)
        turn = json.loads(self.request.call_args.kwargs["prompt"].split("Current user:\n")[-1])
        self.assertEqual(turn, {"role": "owner", "nickname": "@boss", "message": "объясни",
                                "reply_to": {"author": "@alice", "text": "текст"}})
        self.assertEqual(json.loads(self.store.history(1, Settings())[-1])["user"], turn)
        self.assertIn("<b>@alice</b>\nтекст", await self.send(".ai"))
        author.username = None
        self.assertIn("<b>Аня &amp; Ко</b>", await self.send(".ai"))
        self.msg.reply_to_message.sender_chat = SimpleNamespace(title="Новости")
        self.assertIn("<b>Новости</b>", await self.send(".ai"))

    async def test_photo_with_command_caption(self):
        def download(source, file_name):
            Path(file_name).write_bytes(b"photo")
            return file_name

        self.client.download_media.side_effect = download
        self.msg.photo = True
        self.msg.text = None
        for caption, expected in ((".ai", "Describe the attached media."), (".ai Что это?", "Что это?")):
            with self.subTest(caption=caption):
                self.msg.caption = caption
                sent = SimpleNamespace(id=30, edit=AsyncMock(), chat=self.msg.chat)
                self.client.send_message.return_value = sent
                await ai.ai_handler(self.client, self.msg)
                self.assertIs(self.client.download_media.await_args.args[0], self.msg)
                self.assertEqual(self.client.send_message.await_args.kwargs["reply_to_message_id"], self.msg.id)
                self.assertIn("Думаю", self.client.send_message.await_args.args[1])
                params = self.request.await_args.kwargs
                self.assertFalse(params["guest"])
                self.assertIn(expected, params["prompt"])
                self.assertIn("input.jpg", params["prompt"])
                self.assertFalse(Path(params["work"]).exists())
                sent.edit.assert_awaited_once()
                self.assertEqual(self.store.kind(1, 30), "answer")
                self.assertIsNone(self.store.kind(1, self.msg.id))
                self.msg.edit.assert_not_awaited()
                self.msg.delete.assert_not_awaited()

    async def test_photo_reply_without_caption_uses_new_photo(self):
        self.store.mark(1, 42, "answer")
        self.msg.text = self.msg.caption = None
        self.msg.photo = True
        self.msg.reply_to_message_id = 42
        self.msg.reply_to_message = SimpleNamespace(id=42, text="Покажи ещё", reply_to_message_id=41)
        self.client.send_message.return_value = SimpleNamespace(id=43, edit=AsyncMock(), chat=self.msg.chat)

        def download(source, file_name):
            Path(file_name).write_bytes(b"new")
            return file_name

        self.client.download_media.side_effect = download
        await ai.ai_reply(self.client, self.msg)
        self.assertIs(self.client.download_media.await_args.args[0], self.msg)
        self.assertIn("Покажи ещё", self.request.await_args.kwargs["prompt"])
        self.assertEqual(self.store.kind(1, 43), "answer")
        self.msg.caption = ".ai опиши"
        await ai.ai_reply(self.client, self.msg)
        self.request.assert_awaited_once()

    async def photo_response(self, *outputs):
        self.msg.reply_to_message = SimpleNamespace(photo=True, from_user=SimpleNamespace(
            id=2, username="alice"), caption="Что это?")
        def download(reply, file_name):
            from PIL import Image
            Image.new("RGB", (32, 32), "red").save(file_name)
            return file_name

        self.client.download_media.side_effect = download
        self.request.side_effect = agy.dispatch
        with patch.object(agy, "run", side_effect=outputs) as run:
            output = await self.send(".ai Какого цвета?")
        return output, run

    async def test_photo_stream_answer(self):
        stream = '\n'.join([
            '{"event":"step_update","step_update":{"step_type":"tool","text_delta":"PRIVATE"}}',
            '{"event":"step_update","step_update":{"step_type":"agent_response","step_index":3,"state":"ACTIVE","text_delta":"Красный"}}',
            '{"event":"step_update","step_update":{"step_type":"agent_response","step_index":3,"state":"DONE","text_delta":" квадрат."}}',
            '{"event":"result","result":{"status":"SUCCESS","response":""}}',
        ])
        output, run = await self.photo_response((0, stream, ""))
        self.assertIn("Красный квадрат.", output)
        self.assertIn("@alice", output)
        self.assertNotIn("PRIVATE", output)
        run.assert_awaited_once()

    async def test_empty_photo_retry(self):
        empty = '{"event":"result","result":{"status":"SUCCESS","response":""}}'
        ok = '{"event":"result","result":{"status":"SUCCESS","response":"Красный"}}'
        output, run = await self.photo_response((0, empty, ""), (0, ok, ""))
        self.assertIn("Красный", output)
        self.assertEqual(run.await_count, 2)
        first, second = run.await_args_list
        self.assertEqual(first.kwargs["cwd"], second.kwargs["cwd"])
        self.assertIn(b"input.jpg", second.kwargs["data"])
        self.assertFalse(second.kwargs["cwd"].exists())
        self.assertEqual(len(self.store.history(1, Settings())), 1)

    async def test_photo_retry_stops_after_two_empty_results(self):
        stream = '\n'.join([
            '{"event":"step_update","step_update":{"step_type":"agent_response","state":"DONE","text_delta":"Смотрю"}}',
            '{"event":"step_update","step_update":{"step_type":"tool","state":"DONE"}}',
            '{"event":"result","result":{"status":"SUCCESS","response":""}}',
        ])
        output, run = await self.photo_response(*[(0, stream, "")] * 2)
        self.assertIn("дважды", output)
        self.assertEqual(run.await_count, 2)
        self.assertFalse(self.store.history(1, Settings()))

    async def test_attachment_policy_and_unrelated_permission_error(self):
        empty = '{"event":"result","result":{"status":"SUCCESS","response":""}}'
        ok = '{"event":"result","result":{"status":"SUCCESS","response":"Красный"}}'
        output, run = await self.photo_response((0, empty, "Permission denied: cache"), (0, ok, ""))
        self.assertIn("Красный", output)
        args = run.await_args_list[0].args
        work = run.await_args_list[0].kwargs["cwd"]
        settings = json.loads(args[args.index("--settings") + 1])
        self.assertEqual(settings["toolPermission"], "request-review")
        self.assertEqual(settings["agentMode"], "")
        self.assertEqual(settings["permissions"]["allow"], [f"read_file({work})"])
        for rule in ("command(*)", "write_file(*)", "mcp(*)"):
            self.assertIn(rule, settings["permissions"]["deny"])

    async def test_unreadable_attachment_stops_before_cli(self):
        with tempfile.TemporaryDirectory() as work, patch.object(agy, "run") as run:
            (Path(work) / "input.jpg").touch()
            with patch.object(Path, "open", side_effect=PermissionError):
                with self.assertRaisesRegex(agy.AIError, "том"):
                    await agy.chat(work, "test", "auto", False)
            run.assert_not_called()

    async def test_photo_denied(self):
        empty = '{"event":"result","result":{"status":"SUCCESS","response":""}}'
        output, run = await self.photo_response((0, empty, "Permission denied: view_file PRIVATE"))
        self.assertIn("доступ", output)
        self.assertNotIn("PRIVATE", output)
        run.assert_awaited_once()

    async def test_missing_reply_is_loaded_with_photo(self):
        self.msg.reply_to_message_id = 42
        self.client.get_messages.return_value = SimpleNamespace(
            empty=False, caption="описание", photo=True)
        def download(reply, file_name):
            Path(file_name).write_bytes(b"photo")
            return file_name
        self.client.download_media.side_effect = download
        await self.send(".ai объясни")
        prompt = self.request.call_args.kwargs["prompt"]
        for value in ("описание", "объясни", "input.jpg"):
            self.assertIn(value, prompt)

    async def test_follow_up_reuses_original_photo(self):
        original = SimpleNamespace(id=40, caption="описание платы", photo=True)
        self.store.mark(1, 41, "answer")
        self.msg.reply_to_message = SimpleNamespace(
            id=41, text="Это контроллер", reply_to_message_id=40, reply_to_message=original)
        def download(reply, file_name):
            Path(file_name).write_bytes(b"photo")
            return file_name
        self.client.download_media.side_effect = download
        await self.reply(41, "а где питание?")
        self.assertIs(self.client.download_media.call_args.args[0], original)
        prompt = self.request.call_args.kwargs["prompt"]
        for value in ("описание платы", "Это контроллер", "а где питание?", "input.jpg"):
            self.assertIn(value, prompt)

    async def test_sticker_and_thumbnail_fallback(self):
        from PIL import Image

        thumb = SimpleNamespace(file_id="thumb")
        sticker = SimpleNamespace(is_animated=False, thumbs=[thumb])
        self.msg.reply_to_message = SimpleNamespace(sticker=sticker)

        def download(source, file_name):
            if source is not thumb and sticker.is_animated:
                Path(file_name).write_bytes(b"bad tgs")
            else:
                Image.new("RGB", (64, 64), "green").save(file_name, format="WEBP")
            return file_name

        def inspect(action, prompt, work, **kwargs):
            path = Path(work) / "input.png"
            self.assertIn(str(path), prompt)
            self.assertEqual(list(path.parent.iterdir()), [path])
            with Image.open(path) as image:
                self.assertEqual(image.format, "PNG")
            return {"model": "auto", "text": "Ответ"}

        self.client.download_media.side_effect = download
        self.request.side_effect = inspect
        await self.send(".ai")
        self.assertIn("Опиши стикер", self.request.call_args.kwargs["prompt"])
        sticker.is_animated = True
        await self.send(".ai Что означает?")
        self.assertIn("thumbnail", self.request.call_args.kwargs["prompt"])
        self.assertFalse(Path(self.request.call_args.kwargs["work"]).exists())
        sticker.thumbs = []
        self.assertIn("Не удалось прочитать стикер", await self.send(".ai"))
        self.assertEqual(self.request.await_count, 2)

    async def test_media_and_image_cleanup(self):
        def download(reply, file_name):
            Path(file_name).write_bytes(b"photo")
            return file_name

        def generate(action, work, prompt, image, model, effort, **kwargs):
            source = Path(work) / "input.png"
            self.assertIn(str(source), prompt)
            self.assertEqual(source.read_bytes(), b"photo")
            if image:
                (Path(work) / "result.jpg").write_bytes(b"image")
                return "result.jpg"
            raise agy.AIError("test failure")

        self.msg.reply_to_message = SimpleNamespace(document=SimpleNamespace(mime_type="image/png"))
        self.client.download_media.side_effect = download
        self.request.side_effect = generate
        for trigger in ["draw", "нарисуй", "сгенерируй", "generate image", "image:", "/imagine"]:
            await self.send(".ai " + trigger + " cat")
            photo = self.client.send_photo.call_args
            self.assertEqual(photo.kwargs["message_thread_id"], 7)
            self.assertFalse(Path(photo.args[1]).parent.exists())
        self.assertEqual(self.client.send_photo.await_count, 6)
        self.assertIn("test failure", await self.send(".ai explain"))
        self.assertFalse(Path(self.request.call_args.kwargs["work"]).exists())

    async def test_serialized_turns_and_long_responses(self):
        self.request.return_value = {"text": "🦊" * 2300, "model": "auto"}
        await asyncio.gather(self.send(".ai first"), self.send(".ai second"))
        self.assertIn("first", self.request.call_args.kwargs["prompt"])
        self.assertEqual(self.client.send_message.await_count, 2)
        self.assertEqual(self.client.send_message.call_args.kwargs["message_thread_id"], 7)


class ModelTest(unittest.IsolatedAsyncioTestCase):
    def test_effort_variants_share_a_model(self):
        rows = ("gemini-helium-medium    Gemini Helium (Medium)\n"
                "gemini-helium-high    Gemini Helium (High)\n"
                "gemini-flash   Gemini Flash")
        catalog = agy.parse_models(rows)
        self.assertEqual(len(catalog), 2)
        for name in ("Gemini Helium", "google/gemini-helium", "gemini-helium-medium",
                     "Gemini Helium (Medium)", rows.splitlines()[0]):
            self.assertEqual(agy.model_args(catalog, name, "high"),
                             (["--model", "gemini-helium-high"], "Gemini Helium"))
        with self.assertRaisesRegex(agy.AIError, "medium, high"):
            agy.model_args(catalog, "Gemini Helium", "max")
        self.assertEqual(agy.model_args(catalog, "Gemini Flash", "low")[0],
                         ["--effort", "low", "--model", "gemini-flash"])

    async def test_signed_in_but_unavailable(self):
        detail = "Eligibility check failed: not currently available in your location. PRIVATE"
        with patch.object(agy, "run", side_effect=[(0, "", ""), (1, "", detail)]):
            status = await agy.dispatch("status")
        self.assertTrue(status["authenticated"])
        self.assertIn("регион", status["error"])
        self.assertNotIn("PRIVATE", status["error"])

    async def test_chat_error_sources(self):
        for stdout, stderr, expected in [
            ('{"event":"result","result":{"error":"quota exhausted"}}', "", "лимит"),
            ("", "Invalid effort PRIVATE", "уровень"),
            ("", "unknown model PRIVATE", "Модель"),
        ]:
            with patch.object(agy, "run", return_value=(1, stdout, stderr)):
                with self.assertRaisesRegex(agy.AIError, expected) as caught:
                    await agy.chat(".", "test", "auto", False)
                self.assertNotIn("PRIVATE", str(caught.exception))


class CompanionTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.work = self.root / "ai-test"
        self.work.mkdir()
        executable = self.root / "agy"
        executable.write_text('''#!/usr/bin/env python3
import json, sys
from pathlib import Path
args = sys.argv[1:]
if args == ["login", "--no-browser"]:
    print("https://accounts.google.com/test", flush=True)
    sys.exit(0 if input() == "http://localhost:123/?code=ok" else 1)
elif args == ["login", "--status"]:
    sys.exit(0)
elif args == ["models"]:
    print("model-1")
else:
    assert args[args.index("--effort")+1] == "medium"
    assert args[-2:] == ["--model", "model-1"]
    prompt = json.loads(input())["message"]["content"]
    print(json.dumps({"event": "init", "init": {"model": "model-1"}}))
    print(json.dumps({"event": "result", "result": {"status": "SUCCESS", "response": prompt}}))
''')
        executable.chmod(0o700)
        for patches in [patch.dict(os.environ, PATH=f"{self.root}:{os.environ['PATH']}"),
                        patch.multiple(agy, EXCHANGE=temp.name, HOME=self.root, login=agy.Login(),
                                       SOCKET=self.root / "agy.sock")]:
            patches.start()
            self.addCleanup(patches.stop)
        server = await asyncio.start_unix_server(agy.handle, agy.SOCKET, limit=4 * 1024**2)
        self.addCleanup(server.close)
        self.addAsyncCleanup(agy.login.cancel)

    async def test_login_process_and_status(self):
        self.assertIn("accounts.google.com", await agy.request("auth"))
        with self.assertRaises(agy.AIError):
            await agy.request("callback", value="https://invalid.example/?code=secret")
        self.assertIn("✅", await agy.request("callback", value="localhost:123/?code=ok"))
        self.assertEqual(await agy.request("status"), {"authenticated": True, "models": "model-1"})
        with self.assertRaises(agy.AIError):
            await agy.request("callback", value="again")
        await agy.request("auth")
        with self.assertRaises(agy.AIError):
            await agy.request("callback", value="wrong")

    async def test_expiry(self):
        await agy.request("auth")
        process = agy.login.process
        agy.login.timer.cancel()
        agy.login.expire()
        await process.wait()
        with self.assertRaises(agy.AIError):
            await agy.request("callback", value="late")

    async def test_large_stdin_and_confined_workspace(self):
        prompt = "Текст\n" * 20000
        params = dict(prompt=prompt, model="model-1", image=False)
        self.assertEqual((await agy.request("chat", work=str(self.work), **params))["text"], prompt.strip())
        with self.assertRaises(agy.AIError):
            await agy.request("chat", work="/tmp/ai-bad", **params)

    async def test_generated_artifact_only(self):
        conversation = "12345678-1234-1234-1234-123456789012"
        folder = self.root / ".gemini/antigravity-cli/brain" / conversation
        folder.mkdir(parents=True)
        (self.work / "input.jpg").write_bytes(b"input")
        (folder / "bad.png").symlink_to(self.work / "input.jpg")
        with self.assertRaises(agy.AIError):
            agy.collect_image(self.work, conversation)
        (folder / "new.jpg").write_bytes(b"image")
        name = agy.collect_image(self.work, conversation)
        self.assertEqual((self.work / name).read_bytes(), b"image")
        self.assertFalse((folder / "new.jpg").exists())

    async def test_owner_image_delegation_and_nested_artifact(self):
        conversation = "12345678-1234-1234-1234-123456789012"
        folder = self.root / ".gemini/antigravity-cli/brain" / conversation
        profiles = self.root / ".gemini/config/agents"

        async def generate(*args, **kwargs):
            agent = args[args.index("--agent") + 1]
            profile = (profiles / (agent + ".md")).read_text()
            for tool in ("invoke_subagent", "image-generator", "generate_image"):
                self.assertIn(tool, profile)
            (folder / "artifacts").mkdir(parents=True)
            draft = folder / "draft.png"
            draft.write_bytes(b"draft")
            os.utime(draft, (1, 1))
            (folder / "artifacts/final.png").write_bytes(b"final")
            (folder / "empty.jpg").touch()
            result = {"status": "SUCCESS", "conversation_id": conversation}
            return 0, json.dumps({"event": "result", "result": result}), ""

        with patch.object(agy, "run", side_effect=generate):
            name = await agy.chat(self.work, "draw a lighthouse", "auto", True)
        self.assertEqual((self.work / name).read_bytes(), b"final")
        for guest in (True, False):
            with agy.chat_agent("", guest, False) as agent:
                self.assertNotIn("invoke_subagent", (profiles / (agent + ".md")).read_text())

    async def test_missing_image_diagnostics(self):
        conversation = "12345678-1234-1234-1234-123456789012"
        for detail, expected in [("quota exceeded", "квоты"), ("permission denied", "доступе"),
                                 ("", "без файла")]:
            with self.assertRaisesRegex(agy.AIError, expected) as caught:
                agy.collect_image(self.work, conversation, detail + " PRIVATE")
            self.assertNotIn("PRIVATE", str(caught.exception))
