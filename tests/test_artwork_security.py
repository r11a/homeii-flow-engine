"""The unauthenticated item artwork route must not serve or fetch attacker content."""
import ast
import copy
import socket
from unittest.mock import Mock
from aiohttp import web, ClientTimeout, ClientError
from urllib.parse import urlparse, quote, parse_qs, unquote
import asyncio
import hashlib
import importlib.util
import secrets
import time
from pathlib import Path
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase

ROOT = Path(__file__).resolve().parents[1] / "custom_components/homeii_flow"
spec = importlib.util.spec_from_file_location("artwork_security", ROOT / "artwork_security.py")
security = importlib.util.module_from_spec(spec)
spec.loader.exec_module(security)


def _runtime_methods(*names):
    source = ROOT / "runtime.py"
    cls = next(
        node
        for node in ast.parse(source.read_text(encoding="utf-8")).body
        if isinstance(node, ast.ClassDef) and node.name == "HomeiiFlowRuntime"
    )
    methods = [n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name in names]
    ns = {"copy": copy, "hashlib": hashlib, "secrets": secrets, "time": time, "Any": object}
    exec(compile(ast.fix_missing_locations(ast.Module(body=methods, type_ignores=[])), str(source), "exec"), ns)
    return ns


def _runtime(storage=None):
    runtime = SimpleNamespace(
        _storage_namespace="",
        _artwork_source_tokens={},
        _artwork_sources={},
        _external_artwork_sources=set(),
        _storage={} if storage is None else storage,
    )
    runtime._artwork_token_key = lambda: ArtworkTokenTests.ns["_artwork_token_key"](runtime)
    return runtime


class ArtworkTokenTests(TestCase):
    ns = _runtime_methods(
        "register_artwork_source", "resolve_artwork_source", "artwork_source_is_external", "_artwork_token_key"
    )

    def test_token_cannot_be_derived_from_the_source_url(self):
        source = "http://attacker.example/logo.png"
        url = self.ns["register_artwork_source"](_runtime(), source)
        token = url.rsplit("/", 1)[1]
        for namespace in ("", "_child"):
            guess = hashlib.blake2s((namespace + source).encode(), digest_size=18).hexdigest()
            self.assertNotEqual(token, guess)
        # A different installation (different secret key) gets a different token.
        self.assertNotEqual(url, self.ns["register_artwork_source"](_runtime(), source))
        self.assertGreaterEqual(len(token), 32)

    def test_token_is_stable_across_restarts_with_the_stored_key(self):
        storage = {}
        first = self.ns["register_artwork_source"](_runtime(storage), "http://ma/image/9")
        self.assertEqual(len(storage["artwork_token_key"]), 64)
        restarted = self.ns["register_artwork_source"](_runtime(dict(storage)), "http://ma/image/9")
        self.assertEqual(first, restarted)

    def test_token_is_stable_within_a_runtime_and_resolves(self):
        runtime = _runtime()
        first = self.ns["register_artwork_source"](runtime, "http://ma/image/1")
        self.assertEqual(first, self.ns["register_artwork_source"](runtime, "http://ma/image/1"))
        self.assertEqual(self.ns["resolve_artwork_source"](runtime, first.rsplit("/", 1)[1]), "http://ma/image/1")

    def test_external_sources_are_marked(self):
        runtime = _runtime()
        self.ns["register_artwork_source"](runtime, "https://radio.test/logo.png", external=True)
        self.ns["register_artwork_source"](runtime, "http://ma/image/2")
        self.assertTrue(self.ns["artwork_source_is_external"](runtime, "https://radio.test/logo.png"))
        self.assertFalse(self.ns["artwork_source_is_external"](runtime, "http://ma/image/2"))


class ContentTypeTests(TestCase):
    def test_only_images_are_served(self):
        self.assertEqual(security.artwork_content_type("image/png; charset=x"), "image/png")
        self.assertEqual(security.artwork_content_type(""), "image/jpeg")
        self.assertEqual(security.artwork_content_type("application/octet-stream"), "image/jpeg")
        for value in ("text/html", "application/xhtml+xml", "text/xml", "application/javascript", "image/"):
            self.assertIsNone(security.artwork_content_type(value), value)

    def test_headers_block_sniffing_and_script(self):
        headers = security.ARTWORK_SECURITY_HEADERS
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        self.assertIn("sandbox", headers["Content-Security-Policy"])
        self.assertIn("default-src 'none'", headers["Content-Security-Policy"])


class PublicUrlTests(IsolatedAsyncioTestCase):
    @staticmethod
    async def allowed(url, resolver):
        target = security.public_url(url)
        if target is None:
            return False
        try:
            return bool(await security.PublicArtworkResolver(resolver).resolve(target.raw_host, target.port))
        except OSError:
            return False

    @staticmethod
    def resolver(address):
        async def resolve(host, port):
            return [(None, None, None, "", (address, port))]
        return resolve

    async def test_private_and_local_addresses_are_refused(self):
        for address in ("127.0.0.1", "10.0.0.1", "192.168.1.1", "172.16.0.5", "169.254.169.254", "::1", "fe80::1", "::ffff:192.168.1.1", "100.64.0.1", "0.0.0.0"):
            self.assertFalse(await self.allowed("http://logo.test/x.png", self.resolver(address)), address)

    async def test_public_address_is_allowed(self):
        self.assertTrue(await self.allowed("https://logo.test/x.png", self.resolver("93.184.216.34")))

    async def test_mixed_resolution_is_refused(self):
        async def resolve(host, port):
            return [(None, None, None, "", ("93.184.216.34", port)), (None, None, None, "", ("10.0.0.1", port))]
        self.assertFalse(await self.allowed("https://logo.test/x.png", resolve))

    async def test_bad_schemes_and_credentials_are_refused(self):
        public = self.resolver("93.184.216.34")
        for url in ("file:///etc/passwd", "ftp://logo.test/x", "http://user:pw@logo.test/x", "http:///x", "http://logo.test:99999/x"):
            self.assertFalse(await self.allowed(url, public), url)

    async def test_resolution_failure_is_refused(self):
        async def fail(host, port):
            raise OSError("nxdomain")
        self.assertFalse(await self.allowed("http://logo.test/x", fail))


class RadioDirectoryTests(TestCase):
    def test_radio_favicons_are_registered_as_external(self):
        source = ROOT / "radio_directory.py"
        nodes = [n for n in ast.parse(source.read_text(encoding="utf-8")).body if isinstance(n, ast.FunctionDef) and n.name == "station_items"]
        ns = {}
        exec(compile(ast.Module(body=nodes, type_ignores=[]), str(source), "exec"), ns)
        calls = []
        runtime = SimpleNamespace(register_artwork_source=lambda source, **kw: calls.append((source, kw)) or "/api/homeii_flow/artwork/item/t")
        ns["station_items"](runtime, [{"url": "https://radio.test/s", "favicon": "http://10.0.0.1/admin"}])
        self.assertEqual(calls, [("http://10.0.0.1/admin", {"external": True})])

# Exercise both real proxy methods with in-memory transports. Never contact a station.


def proxy_views():
    tree = ast.parse((ROOT / "__init__.py").read_text(encoding="utf-8"))
    tree.body = [n for n in tree.body if isinstance(n, ast.ClassDef) and n.name in {
        "HomeiiFlowArtworkProxyView", "HomeiiFlowItemArtworkProxyView"}]
    ns = dict(vars(security), HomeAssistantView=object, HomeAssistant=object, web=web,
              ClientError=ClientError, ClientTimeout=ClientTimeout, hashlib=hashlib,
              MAX_ARTWORK_BYTES=1024, DOMAIN="homeii_flow", urlparse=urlparse, quote=quote,
              parse_qs=parse_qs, unquote=unquote, async_get_clientsession=lambda hass: hass.session)
    exec(compile(tree, "artwork-views", "exec"), ns)
    return ns["HomeiiFlowItemArtworkProxyView"]


class ProxyContract(IsolatedAsyncioTestCase):
    View = proxy_views()

    def setUp(self):
        self.png = b"\x89PNG\r\n\x1a\n" + bytes(64)
        self.session = Mock()
        self.view = self.View(SimpleNamespace(session=self.session))
        self.view._public_client = Mock(return_value=self.session)
        self.view._local_origin = lambda: "http://ha.test"
        self.runtime = _runtime()
        ns = _runtime_methods("register_artwork_source", "resolve_artwork_source", "artwork_source_is_external",
                              "cached_artwork_content", "cache_artwork_content", "_persistent_cache_result",
                              "_restore_persistent_cache_result")
        self.runtime._artwork_content_cache = {}
        for name, value in ns.items():
            if callable(value) and not name.startswith("__") and hasattr(value, "__globals__"):
                setattr(self.runtime, name, value.__get__(self.runtime))
        self.runtime.music_assistant_base_urls = lambda: ["http://ma.test"]
        self.runtime.music_assistant_tokens = lambda: ["fixture"]
        self.view.hass.data = {"homeii_flow": {"instance_runtimes": {"primary": self.runtime}}}

    def response(self, body, status=200, mime="image/png", size=None):
        class FakeResponse:
            async def __aenter__(inner):
                return inner

            async def __aexit__(inner, *_):
                pass

            async def iter_chunked(inner, limit):
                yield body[:64]
                yield body[64:]

        r = FakeResponse()
        r.status, r.content, r.content_length = status, r, size
        r.headers = {"Content-Type": mime}
        self.session.get.return_value = r

    async def test_restored_external_flag_and_legacy_cache(self):
        r = self.runtime
        src = "https://station.test/logo"
        url = r.register_artwork_source(src, external=True)
        compact, sources = r._persistent_cache_result({"items": [{"image":url}]})
        r._external_artwork_sources.clear()
        r._artwork_sources.clear()
        restored = r._restore_persistent_cache_result(compact, sources)
        self.assertEqual(restored["items"][0]["image"], url)
        self.assertTrue(r.artwork_source_is_external(src))
        legacy = {"image":"/api/homeii_flow/artwork/item/old"}
        source = "https://radio.test/art"
        new = r._restore_persistent_cache_result(legacy, {"old":source})
        self.assertTrue(r.artwork_source_is_external(source))
        self.assertEqual(r.resolve_artwork_source(new["image"].split("/")[-1]), source)
        self.assertNotIn("artwork_token_key", str(compact))

    async def test_connect_only_to_checked_addresses(self):
        calls = []
        async def lookup(host, port):
            calls.append(host)
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34",port))]
        answers = await security.PublicArtworkResolver(lookup).resolve("station.test",443)
        self.assertEqual(calls, ["station.test"])
        self.assertEqual(answers[0]["host"], "93.184.216.34")
        self.assertEqual(answers[0]["hostname"], "station.test")
        self.assertTrue(answers[0]["flags"] & socket.AI_NUMERICHOST)
        for url in ("http://127.0.0.1", "http://[::1]", "http://224.0.0.1", "https://user@radio.test"):
            self.assertIsNone(security.public_url(url))
        async with security.public_session() as session:
            self.assertFalse(session.trust_env)
            self.assertIsInstance(session.cookie_jar, security.DummyCookieJar)

    async def test_external_isolated_from_ma_and_cache_revalidation(self):
        src = "https://station.test/imageproxy/cover"
        token = self.runtime.register_artwork_source(src, external=True).split("/")[-1]
        self.response(self.png, mime="application/octet-stream")
        first = await self.view.get(SimpleNamespace(headers={}), token)
        self.assertEqual(first.content_type, "image/png")
        self.assertEqual(first.headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(str(self.session.get.call_args.args[0]), src)
        self.assertNotIn("Authorization", self.session.get.call_args.kwargs["headers"])
        self.assertFalse(self.session.get.call_args.kwargs["allow_redirects"])
        second = await self.view.get(SimpleNamespace(headers={"If-None-Match":first.headers["ETag"]}), token)
        self.assertEqual(second.status, 304)
        self.assertIn("sandbox", second.headers["Content-Security-Policy"])
        self.session.get.assert_called_once()

    async def test_archive_cover_redirect_uses_public_client_and_caches_original(self):
        name = "mbid-release-1_thumb1200.jpg"
        src = f"https://archive.org/download/mbid-release/{name}"
        token = self.runtime.register_artwork_source(src).split("/")[-1]
        self.response(b"", 302)
        redirect = self.session.get.return_value
        dest = f"https://ia800.us.archive.org/12/items/mbid-release/{name}"
        redirect.headers["Location"] = dest
        self.response(self.png)
        self.session.get.side_effect = [redirect, self.session.get.return_value]
        for _ in range(2):
            response = await self.view.get(SimpleNamespace(headers={}), token)
            self.assertEqual(response.body, self.png)
        self.assertEqual([str(c.args[0]) for c in self.session.get.call_args_list], [src, dest])
        for call in self.session.get.call_args_list:
            self.assertFalse(call.kwargs["allow_redirects"])
            self.assertNotIn("Authorization", call.kwargs["headers"])

    async def test_archive_redirect_cannot_change_trust_or_file(self):
        src = "https://archive.org/download/mbid-release/mbid-release-1.jpg"
        token = self.runtime.register_artwork_source(src).split("/")[-1]
        for destination in (
            "http://ia.archive.org/mbid-release-1.jpg",
            "https://ia.archive.org.example/mbid-release-1.jpg",
            "https://user@ia.archive.org/mbid-release-1.jpg",
            "https://ia.archive.org:1234/mbid-release-1.jpg",
            "https://ia.archive.org/other.jpg", "http://ma.test/cover", "/private",
        ):
            self.session.get.reset_mock()
            self.response(b"", 302)
            self.session.get.return_value.headers["Location"] = destination
            with self.assertRaises(web.HTTPNotFound):
                await self.view.get(SimpleNamespace(headers={}), token)
            self.session.get.assert_called_once()

    async def test_archive_mirror_redirects_are_bounded_and_still_require_raster(self):
        src = "https://archive.org/download/mbid-release/mbid-release-1.jpg"
        token = self.runtime.register_artwork_source(src).split("/")[-1]
        self.response(b"", 302)
        redirect = self.session.get.return_value
        redirect.headers["Location"] = "https://ia.archive.org/items/mbid-release-1.jpg"
        with self.assertRaises(web.HTTPNotFound):
            await self.view.get(SimpleNamespace(headers={}), token)
        self.assertEqual(self.session.get.call_count, 3)
        self.response(b"invalid image")
        self.session.get.side_effect = [redirect, self.session.get.return_value]
        with self.assertRaises(web.HTTPNotFound):
            await self.view.get(SimpleNamespace(headers={}), token)
        self.assertFalse(self.runtime._artwork_content_cache)

    async def test_reject_redirects_invalid_bodies_and_oversize(self):
        token = self.runtime.register_artwork_source("https://logo.test/a", external=True).split("/")[-1]
        for args in [(self.png,302), (b"not an image",), (self.png,200,"text/html"),
                     (self.png + bytes(1024),), (self.png,200,"image/png",1025)]:
            self.response(*args)
            with self.assertRaises(web.HTTPNotFound):
                await self.view.get(SimpleNamespace(headers={}),token)
        self.assertFalse(self.runtime._artwork_content_cache)

    async def test_trusted_music_assistant_art_keeps_auth_and_cache_budget(self):
        token = self.runtime.register_artwork_source("/imageproxy/cover").split("/")[-1]
        self.response(self.png)
        await self.view.get(SimpleNamespace(headers={}), token)
        self.assertEqual(self.session.get.call_args.kwargs["headers"]["Authorization"], "Bearer fixture")
        self.view._public_client.assert_not_called()
        large = bytes(5 * 1024 * 1024)
        for i in range(20):
            self.runtime.cache_artwork_content(str(i), large, "image/png")
        self.assertLessEqual(len(self.runtime._artwork_content_cache), 9)
