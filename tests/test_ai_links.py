import socket
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from services import ai_links


class LinkTests(unittest.IsolatedAsyncioTestCase):
    def test_destination_checks(self):
        for url in ("file:///etc/hosts", "http://localhost", "https://a.example:8080",
                    "https://user:pass@example.org", "http://[::1]/"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                ai_links.checked_url(url)
        self.assertEqual(ai_links.checked_url("https://example.org").port, 443)
        for ip in ("127.0.0.1", "10.1.1.1", "192.168.1.1", "169.254.169.254",
                   "168.63.129.16", "100.64.0.1", "224.0.0.1"):
            with self.subTest(ip=ip), self.assertRaises(OSError):
                ai_links.public_socket((socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 80)))

    def test_article(self):
        html = b"<nav>Home</nav><article>Hello<script>Bad</script> world</article>"
        self.assertEqual(ai_links.extract(html, "text/html", None), "Hello world")
        self.assertEqual(len(ai_links.extract(b"x" * 7000, "text/plain", None)), 6000)

    async def test_links_bounded_and_unavailable(self):
        msg = SimpleNamespace(entities=[SimpleNamespace(url="https://example.org/a")])
        with patch.object(ai_links, "fetch", new=AsyncMock(side_effect=OSError)) as fetch:
            result = await ai_links.excerpts(msg, "https://example.org/a. https://example.org/a "
                                            "https://example.org/b https://example.org/c https://example.org/d")
            self.assertEqual(fetch.await_count, 3)
            self.assertIn('"excerpt": null', result)
            self.assertNotIn("example.org/d", result)
