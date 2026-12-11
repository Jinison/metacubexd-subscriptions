"""Isolated tests: synthetic URLs only, never the user's live configuration."""
import json
from pathlib import Path
import stat
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from unittest.mock import patch

import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from sub_manager import (  # noqa: E402
    ApiError, Manager, Mihomo, checked_url, load_token, make_handler,
    masked_url, parse_config, revision,
)
from install_ui import install  # noqa: E402

FIXTURE = """mixed-port: 7898
mode: rule
secret: synthetic-local-secret-for-tests
proxy-providers: {}
proxy-groups:
- name: Manual
  type: select
  proxies: [DIRECT]
- name: Auto
  type: url-test
  proxies: [DIRECT]
  url: https://example.invalid/health
  interval: 600
rules:
- MATCH,Manual
"""


class FakeRuntime:
    def __init__(self):
        self.valid = True
        self.reload_failures = 0
        self.reload_calls = 0
        self.routes = []
        self.modify = None

    def validate(self, candidate):
        parse_config(candidate.read_text(encoding="utf-8"))
        if self.modify:
            self.modify()
        if not self.valid:
            raise ApiError("Rejected by test validator")

    def reload(self, path, secret):
        self.reload_calls += 1
        if self.reload_failures:
            self.reload_failures -= 1
            raise ApiError("Synthetic reload failure", 502)

    def request(self, route, secret, method="GET", data=None):
        self.routes.append((route, method))
        return {"providers": {}}


class ManagerTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="submgr-test-")
        self.root = Path(self.directory.name)
        self.path = self.root / "config.yaml"
        self.path.write_text(FIXTURE, encoding="utf-8")
        self.runtime = FakeRuntime()
        self.manager = Manager(self.path, self.runtime)

    def tearDown(self):
        self.directory.cleanup()

    def payload(self, name="Example"):
        return {
            "name": name,
            "url": "https://example.invalid/private-path?token=synthetic-test-marker",
            "revision": revision(self.path.read_text(encoding="utf-8")),
        }

    def test_add_creates_provider_and_all_compatible_group_references(self):
        self.manager.change("add", self.payload())
        data = parse_config(self.path.read_text(encoding="utf-8"))
        self.assertEqual(data["proxy-providers"]["Example"]["type"], "http")
        self.assertTrue(all(g["use"] == ["Example"] for g in data["proxy-groups"]))
        self.assertEqual(data["rules"], ["MATCH,Manual"])
        self.assertEqual(self.runtime.reload_calls, 1)
        self.assertTrue(list(self.root.glob("config.yaml.submgr-backup-*")))
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)

    def test_delete_removes_provider_and_use_but_keeps_static_nodes(self):
        self.manager.change("add", self.payload())
        payload = self.payload()
        self.manager.change("remove", payload)
        data = parse_config(self.path.read_text(encoding="utf-8"))
        self.assertEqual(data["proxy-providers"], {})
        self.assertTrue(all("use" not in group for group in data["proxy-groups"]))
        self.assertTrue(all(group["proxies"] == ["DIRECT"] for group in data["proxy-groups"]))

    def test_yaml_special_name_and_quoted_url_round_trip(self):
        payload = self.payload('Provider: "quoted" # / name')
        payload["url"] = 'https://example.invalid/sub?name="quoted"&mode=test'
        self.manager.change("add", payload)
        data = parse_config(self.path.read_text(encoding="utf-8"))
        self.assertIn(payload["name"], data["proxy-providers"])
        self.assertEqual(data["proxy-providers"][payload["name"]]["url"], payload["url"])

    def test_stale_revision_never_changes_file(self):
        payload = self.payload()
        payload["revision"] = "stale"
        with self.assertRaises(ApiError) as result:
            self.manager.change("add", payload)
        self.assertEqual(result.exception.status, 409)
        self.assertEqual(self.path.read_text(encoding="utf-8"), FIXTURE)

    def test_failed_validation_never_replaces_live_config(self):
        self.runtime.valid = False
        with self.assertRaises(ApiError):
            self.manager.change("add", self.payload())
        self.assertEqual(self.path.read_text(encoding="utf-8"), FIXTURE)
        self.assertEqual(self.runtime.reload_calls, 0)

    def test_reload_failure_restores_file_and_reloads_original(self):
        self.runtime.reload_failures = 1
        with self.assertRaisesRegex(ApiError, "rolled back"):
            self.manager.change("add", self.payload())
        self.assertEqual(self.path.read_text(encoding="utf-8"), FIXTURE)
        self.assertEqual(self.runtime.reload_calls, 2)

    def test_unconfirmed_runtime_rollback_is_reported(self):
        self.runtime.reload_failures = 2
        with self.assertRaisesRegex(ApiError, "unconfirmed"):
            self.manager.change("add", self.payload())
        self.assertEqual(self.path.read_text(encoding="utf-8"), FIXTURE)

    def test_external_config_change_during_validation_is_not_overwritten(self):
        other = FIXTURE + "# external editor\n"
        self.runtime.modify = lambda: self.path.write_text(other, encoding="utf-8")
        with self.assertRaises(ApiError):
            self.manager.change("add", self.payload())
        self.assertEqual(self.path.read_text(encoding="utf-8"), other)

    def test_duplicate_provider_and_missing_delete_rejected(self):
        self.manager.change("add", self.payload())
        with self.assertRaises(ApiError):
            self.manager.change("add", self.payload())
        with self.assertRaises(ApiError):
            self.manager.change("remove", self.payload("Missing"))

    def test_explicit_group_targeting(self):
        payload = self.payload()
        payload["groups"] = ["Manual"]
        self.manager.change("add", payload)
        data = parse_config(self.path.read_text(encoding="utf-8"))
        self.assertEqual(data["proxy-groups"][0]["use"], ["Example"])
        self.assertNotIn("use", data["proxy-groups"][1])

    def test_listing_never_returns_url_credentials(self):
        self.manager.change("add", self.payload())
        output = json.dumps(self.manager.listing())
        self.assertNotIn("synthetic-test-marker", output)
        self.assertNotIn("private-path", output)
        self.assertIn("[hidden]", output)

    def test_refresh_encodes_provider_name_as_one_path_segment(self):
        name = "Example / name"
        self.manager.change("add", self.payload(name))
        self.manager.refresh({"name": name})
        self.assertEqual(self.runtime.routes[-1], ("/providers/proxies/Example%20%2F%20name", "PUT"))

    def test_unsafe_urls_rejected_before_write(self):
        for url in ["file:///tmp/secrets", "ftp://example.invalid", "https://user:pass@example.invalid", "https://example.invalid/#fragment", "https://example.invalid/\ninjected"]:
            with self.subTest(url=url), self.assertRaises(ApiError):
                checked_url(url)

    def test_duplicate_yaml_keys_rejected(self):
        with self.assertRaises(ApiError):
            parse_config("mode: rule\nmode: global\n")

    def test_kernel_endpoint_is_loopback_only(self):
        with self.assertRaises(ApiError):
            Mihomo("mihomo", self.root, "https://example.invalid")

    def test_token_is_generated_private_and_reused(self):
        path = self.root / ".submgr-token"
        token = load_token(path)
        self.assertGreaterEqual(len(token), 32)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(load_token(path), token)

    def test_token_with_world_read_permissions_rejected(self):
        path = self.root / "bad-token"
        path.write_text("x" * 40)
        path.chmod(0o644)
        with self.assertRaises(ApiError):
            load_token(path)

    def test_install_ui_is_idempotent_and_backs_up_html(self):
        ui = self.root / "ui"
        ui.mkdir()
        original = "<html><body>Test</body></html>"
        (ui / "index.html").write_text(original)
        install(ui)
        install(ui)
        self.assertEqual((ui / "index.html").read_text().count("submgr.js"), 1)
        backups = list(ui.glob("index.html.before-subscriptions-*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(), original)


class HttpTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="submgr-http-test-")
        path = Path(self.directory.name) / "config.yaml"
        path.write_text(FIXTURE)
        self.token = "synthetic-management-token-at-least-32-chars"
        self.origin = "http://127.0.0.1:9098"
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(
            Manager(path, FakeRuntime()), self.token, {self.origin}
        ))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self.base = "http://127.0.0.1:" + str(self.server.server_port)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.directory.cleanup()

    def request(self, path="/api/list", headers=None, body=None, method=None):
        req = urllib.request.Request(self.base + path, data=body, headers=headers or {}, method=method)
        try:
            response = self.opener.open(req, timeout=5)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            return response.status, dict(response.headers), json.loads(response.read())

    def test_missing_token_fails_closed(self):
        code, _, _ = self.request()
        self.assertEqual(code, 401)

    def test_valid_token_allows_listing_and_no_store(self):
        code, headers, data = self.request(headers={"Authorization": "Bearer " + self.token, "Origin": self.origin})
        self.assertEqual(code, 200)
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(headers["Access-Control-Allow-Origin"], self.origin)
        self.assertTrue(data["ok"])

    def test_disallowed_origin_blocked_even_with_token(self):
        code, headers, _ = self.request(headers={"Authorization": "Bearer " + self.token, "Origin": "https://example.invalid"})
        self.assertEqual(code, 403)
        self.assertNotIn("Access-Control-Allow-Origin", headers)

    def test_dns_rebinding_host_header_blocked(self):
        code, _, _ = self.request(headers={"Authorization": "Bearer " + self.token, "Host": "attacker.invalid"})
        self.assertEqual(code, 403)

    def test_non_json_and_malformed_json_rejected(self):
        auth = {"Authorization": "Bearer " + self.token}
        code, _, _ = self.request("/api/add", auth, b"data")
        self.assertEqual(code, 415)
        code, _, _ = self.request("/api/add", {**auth, "Content-Type": "application/json"}, b"{")
        self.assertEqual(code, 400)

    def test_preflight_requires_allowed_origin(self):
        code, _, _ = self.request(headers={"Origin": self.origin}, method="OPTIONS")
        self.assertEqual(code, 200)
        code, _, _ = self.request(headers={"Origin": "https://example.invalid"}, method="OPTIONS")
        self.assertEqual(code, 403)

    def test_unknown_endpoint_is_not_prefix_matched(self):
        code, _, _ = self.request("/api/list-pretend", {"Authorization": "Bearer " + self.token})
        self.assertEqual(code, 404)


if __name__ == "__main__":
    unittest.main()
