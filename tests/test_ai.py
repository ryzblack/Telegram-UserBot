import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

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
        self.assertFalse(store.history(2, Settings(pause=0)))

    def test_token_budget_preserves_complete_newest_turns(self):
        self.assertEqual(trim(["older " * 100, "latest"], 5), ["latest"])
        self.assertEqual(trim(["one very long message"], 1), [])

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
        self.request = AsyncMock(return_value="<reply>&")
        self.client = AsyncMock()
        self.client.me = SimpleNamespace(id=1)
        self.msg = SimpleNamespace(
            chat=SimpleNamespace(id=1), reply_to_message=None, message_thread_id=7,
            edit=AsyncMock(), delete=AsyncMock(),
        )
        patches = patch.multiple(ai, memory=self.store, request=self.request, EXCHANGE=temp.name)
        patches.start()
        self.addCleanup(patches.stop)

    async def send(self, command):
        self.msg.text = command
        await ai.ai_handler(self.client, self.msg)
        return self.msg.edit.call_args.args[0]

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
        for setting in ["model gemini-test", "memory 200", "pause 0", "system <test>", "mode concise"]:
            await self.send(".ai " + setting)
        self.request.assert_not_awaited()
        self.request.return_value = {"authenticated": True, "models": "a & b"}
        menu = await self.send(".ai settings")
        for value in ["Authenticated", "a &amp; b", "&lt;test&gt;", "200 tokens", "gemini-test"]:
            self.assertIn(value, menu)
        self.msg.reply_to_message = SimpleNamespace(text="original text")
        self.request.return_value = "<reply>&"
        self.assertEqual(await self.send("!ai"), "&lt;reply&gt;&amp;")
        params = self.request.call_args.kwargs
        self.assertEqual(params["model"], "gemini-test")
        for value in ["original text", "<test>", ai.MODES["concise"]]:
            self.assertIn(value, params["prompt"])
        self.msg.reply_to_message = None
        await self.send(".ai follow-up")
        self.assertIn("original text", self.request.call_args.kwargs["prompt"])
        await self.send(".ai reset")
        await self.send(".ai new")
        self.assertNotIn("original text", self.request.call_args.kwargs["prompt"])
        await self.send(".ai clear")
        self.assertFalse(self.store.history(1, Settings()))

    async def test_media_and_image_cleanup(self):
        def download(reply, file_name):
            Path(file_name).write_bytes(b"photo")
            return file_name

        def generate(action, work, prompt, image, model):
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
        self.request.return_value = "🦊" * 2300
        await asyncio.gather(self.send(".ai first"), self.send(".ai second"))
        self.assertIn("first", self.request.call_args.kwargs["prompt"])
        self.assertEqual(self.client.send_message.await_count, 2)
        self.assertEqual(self.client.send_message.call_args.kwargs["message_thread_id"], 7)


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
    assert args[-2:] == ["--model", "model-1"]
    prompt = json.loads(input())["message"]["content"]
    print(json.dumps({"event": "init"}))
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
        self.assertEqual(await agy.request("chat", work=str(self.work), **params), prompt.strip())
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
