import gzip
import json
import tempfile
import unittest
from pathlib import Path

import av
from PIL import Image

from services.ai_stickers import convert


class StickerTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    async def test_webp(self):
        source = self.root / "sticker.webp"
        Image.new("RGBA", (256, 256), "red").save(source, lossless=True)
        self.assertTrue(await convert(source))
        self.assertFalse(source.exists())
        with Image.open(self.root / "input.png") as image:
            self.assertEqual(image.getpixel((256, 256)), (255, 0, 0))

    async def test_tgs(self):
        source = self.root / "sticker.tgs"
        data = {"v":"5.7.0", "fr":30, "ip":0, "op":30, "w":512, "h":512,
                "layers":[{"ty":1, "sw":512, "sh":512, "sc":"#ff0000",
                           "ip":0, "op":30, "ks":{"o":{"k":100}}}]}
        source.write_bytes(gzip.compress(json.dumps(data).encode()))
        self.assertTrue(await convert(source))
        with Image.open(self.root / "input.png") as image:
            self.assertEqual(image.size, (1152, 768))
            self.assertEqual(image.getpixel((100, 100)), (255, 0, 0))

    async def test_webm(self):
        source = self.root / "sticker.webm"
        with av.open(str(source), "w") as video:
            stream = video.add_stream("libvpx-vp9", rate=10)
            stream.codec_context.width = stream.codec_context.height = 64
            for color in ("red", "blue"):
                frame = av.VideoFrame.from_image(Image.new("RGB", (64, 64), color))
                video.mux(stream.encode(frame))
            video.mux(stream.encode())
        self.assertTrue(await convert(source))
        with Image.open(self.root / "input.png") as image:
            self.assertGreater(image.getpixel((192, 192))[0], 200)
            self.assertGreater(image.getpixel((576, 192))[2], 200)
