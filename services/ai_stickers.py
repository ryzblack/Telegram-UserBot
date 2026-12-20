"""Render a Telegram sticker in a short-lived process, separate from the userbot."""

import asyncio
import gzip
import json
import sys
from pathlib import Path


def sample(count):
    if count < 1:
        raise ValueError("Empty sticker")
    return [int((i + 0.5) * count / min(count, 6)) for i in range(min(count, 6))]


def frames(source):
    from PIL import Image

    if source.suffix == ".tgs":
        from rlottie_python import LottieAnimation

        with gzip.open(source) as stream:
            data = stream.read(4 * 1024**2 + 1)
        if len(data) > 4 * 1024**2 or any("p" in item for item in json.loads(data).get("assets", [])):
            raise ValueError("Unsupported sticker assets")
        with LottieAnimation.from_data(data.decode()) as animation:
            return [animation.render_pillow_frame(i, width=384, height=384)
                    for i in sample(animation.lottie_animation_get_totalframe())]

    if source.suffix == ".webm":
        import av

        with av.open(str(source), format="webm") as video:
            stream = video.streams.video[0]
            if max(stream.codec_context.width, stream.codec_context.height) > 512:
                raise ValueError("Oversized sticker")
            # Telegram WebM stickers use VP9 with an optional alpha channel.
            decoder = av.CodecContext.create("libvpx-vp9", "r")
            decoded = []
            for packet in video.demux(stream):
                for frame in decoder.decode(packet):
                    if len(decoded) >= 100 or max(frame.width, frame.height) > 512:
                        raise ValueError("Oversized sticker")
                    decoded.append(frame)
            images = []
            for i in sample(len(decoded)):
                frame = decoded[i].reformat(format="rgba")
                plane = frame.planes[0]
                images.append(Image.frombytes("RGBA", (frame.width, frame.height), bytes(plane),
                                              "raw", "RGBA", plane.line_size))
            return images

    with Image.open(source, formats=("WEBP", "PNG", "JPEG")) as image:
        if max(image.size) > 1024:
            raise ValueError("Oversized sticker")
        return [image.convert("RGBA")]


def render(source):
    from PIL import Image

    images = frames(source)
    cols = min(len(images), 3)
    size = 512 if len(images) == 1 else 384
    sheet = Image.new("RGB", (cols * size, ((len(images) + cols - 1) // cols) * size), "#8896a3")
    for index, image in enumerate(images):
        image.thumbnail((size, size))
        x = index % cols * size + (size - image.width) // 2
        y = index // cols * size + (size - image.height) // 2
        sheet.paste(image, (x, y), image.getchannel("A") if "A" in image.getbands() else None)
    sheet.save(source.with_name("input.png"))


async def convert(source):
    process = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "services.ai_stickers", str(source),
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        return await asyncio.wait_for(process.wait(), 12) == 0
    except asyncio.TimeoutError:
        return False
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
        source.unlink(missing_ok=True)


if __name__ == "__main__":
    render(Path(sys.argv[1]))
