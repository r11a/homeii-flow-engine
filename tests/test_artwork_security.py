"""The unauthenticated item artwork route must not serve or fetch attacker content."""
import ast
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
    ns = {"hashlib": hashlib, "secrets": secrets, "time": time, "Any": object}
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
    def resolver(address):
        async def resolve(host, port):
            return [(None, None, None, "", (address, port))]
        return resolve

    async def test_private_and_local_addresses_are_refused(self):
        for address in ("127.0.0.1", "10.0.0.1", "192.168.1.1", "172.16.0.5", "169.254.169.254", "::1", "fe80::1", "::ffff:192.168.1.1", "100.64.0.1", "0.0.0.0"):
            self.assertFalse(await security.is_public_http_url("http://logo.test/x.png", self.resolver(address)), address)

    async def test_public_address_is_allowed(self):
        self.assertTrue(await security.is_public_http_url("https://logo.test/x.png", self.resolver("93.184.216.34")))

    async def test_mixed_resolution_is_refused(self):
        async def resolve(host, port):
            return [(None, None, None, "", ("93.184.216.34", port)), (None, None, None, "", ("10.0.0.1", port))]
        self.assertFalse(await security.is_public_http_url("https://logo.test/x.png", resolve))

    async def test_bad_schemes_and_credentials_are_refused(self):
        public = self.resolver("93.184.216.34")
        for url in ("file:///etc/passwd", "ftp://logo.test/x", "http://user:pw@logo.test/x", "http:///x", "http://logo.test:99999/x"):
            self.assertFalse(await security.is_public_http_url(url, public), url)

    async def test_resolution_failure_is_refused(self):
        async def fail(host, port):
            raise OSError("nxdomain")
        self.assertFalse(await security.is_public_http_url("http://logo.test/x", fail))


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
