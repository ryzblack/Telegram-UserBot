import sys
import types


class DummyFilter:
    def __or__(self, other):
        return self

    def __and__(self, other):
        return self


class DummyClient:
    @staticmethod
    def on_message(*args, **kwargs):
        return lambda func: func


class DummyFilters:
    me = DummyFilter()
    reply = DummyFilter()
    incoming = DummyFilter()

    @staticmethod
    def command(*args, **kwargs):
        return DummyFilter()


class DummyMessage:
    pass


class DummyMedia:
    def __init__(self, media, caption=""):
        self.media = media
        self.caption = caption


class DummyVideo(DummyMedia):
    pass


def install_pyrogram_stubs():
    pyrogram = types.ModuleType("pyrogram")
    pyrogram.Client = DummyClient
    pyrogram.filters = DummyFilters()

    pyrogram_types = types.ModuleType("pyrogram.types")
    pyrogram_types.Message = DummyMessage
    pyrogram_types.InputMediaPhoto = DummyMedia
    pyrogram_types.InputMediaVideo = DummyVideo

    sys.modules.setdefault("pyrogram", pyrogram)
    sys.modules.setdefault("pyrogram.types", pyrogram_types)

    config = types.ModuleType("config")
    config.api_id = 1
    config.api_hash = "test"
    config.DEFAULT_CITY = "Moscow"
    config.SPOTIFY_CLIENT_ID = ""
    config.SPOTIFY_CLIENT_SECRET = ""
    config.SPOTIFY_REFRESH_TOKEN = ""
    sys.modules.setdefault("config", config)
