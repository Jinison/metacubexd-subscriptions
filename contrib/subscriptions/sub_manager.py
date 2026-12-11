#!/usr/bin/env python3
"""Local subscription API for the MetaCubeXD subscription-manager fork.

Copyright (c) 2026 Jinison. MIT licensed; see the repository LICENSE.
Upstream dashboard: https://github.com/MetaCubeX/metacubexd (MIT).
This optional companion never serves or returns the complete Mihomo config.
"""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import subprocess
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import yaml

MAX_BODY = 32768
GROUP_TYPES = {"select", "url-test", "fallback", "load-balance"}


class ApiError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


class UniqueLoader(yaml.SafeLoader):
    pass


def unique_mapping(loader, node, deep=False):
    result = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in result:
            raise ApiError("Configuration has duplicate YAML keys.")
        result[key] = loader.construct_object(value_node, deep=deep)
    return result


UniqueLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, unique_mapping
)


def parse_config(text: str) -> dict:
    try:
        data = yaml.load(text, Loader=UniqueLoader)
    except (yaml.YAMLError, TypeError, ValueError) as exc:
        raise ApiError("Cannot parse configuration YAML; no changes made.") from exc
    if not isinstance(data, dict):
        raise ApiError("Configuration must be a YAML mapping.")
    providers = data.get("proxy-providers", {})
    groups = data.get("proxy-groups", [])
    if not isinstance(providers, dict) or not isinstance(groups, list):
        raise ApiError("Invalid proxy-providers or proxy-groups structure.")
    if any(not isinstance(g, dict) for g in groups):
        raise ApiError("Each proxy group must be a mapping.")
    return data


def revision(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def checked_name(value) -> str:
    if not isinstance(value, str):
        raise ApiError("A subscription name is required.")
    value = value.strip()
    if not value or len(value) > 80 or any(ord(c) < 32 for c in value):
        raise ApiError("Name must contain 1-80 printable characters.")
    return value


def checked_url(value) -> str:
    if not isinstance(value, str) or len(value) > 8192:
        raise ApiError("A valid HTTP(S) subscription URL is required.")
    value = value.strip()
    try:
        parsed = urllib.parse.urlsplit(value)
        valid = (
            parsed.scheme in {"https", "http"}
            and parsed.hostname
            and not parsed.username
            and not parsed.password
            and not parsed.fragment
            and not any(c.isspace() for c in value)
        )
        parsed.port
    except ValueError:
        valid = False
    if not valid:
        raise ApiError("Use an HTTP(S) URL without userinfo, fragments or whitespace.")
    return value


def masked_url(value: str) -> str:
    try:
        parsed = urllib.parse.urlsplit(value)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            return "[hidden]"
        host = parsed.hostname
        if ":" in host:
            host = "[" + host + "]"
        port = ":" + str(parsed.port) if parsed.port else ""
        return parsed.scheme + "://" + host + port + "/[hidden]"
    except (ValueError, TypeError):
        return "[hidden]"


def atomic_write(path: Path, text: str):
    fd, temporary = tempfile.mkstemp(prefix=".submgr-write-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


class Mihomo:
    def __init__(self, binary: str, directory: Path, endpoint: str):
        parsed = urllib.parse.urlsplit(endpoint)
        if (
            parsed.scheme not in {"http", "https"}
            or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}
            or parsed.username or parsed.password or parsed.query or parsed.fragment
            or parsed.path not in {"", "/"}
        ):
            raise ApiError("The Mihomo endpoint must be a local loopback origin.")
        self.binary = binary
        self.directory = directory
        self.endpoint = endpoint.rstrip("/")
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def validate(self, candidate: Path):
        try:
            result = subprocess.run(
                [self.binary, "-t", "-d", str(self.directory), "-f", str(candidate)],
                capture_output=True, timeout=90, check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ApiError("Mihomo validation could not run; no changes made.", 503) from exc
        if result.returncode != 0:
            # Raw parser output may contain node passwords or subscription URLs.
            raise ApiError("Mihomo rejected the candidate configuration; no changes made.")

    def request(self, route: str, secret: str, method="GET", data=None):
        body = None if data is None else json.dumps(data).encode("utf-8")
        request = urllib.request.Request(self.endpoint + route, data=body, method=method)
        request.add_header("Authorization", "Bearer " + secret)
        if body is not None:
            request.add_header("Content-Type", "application/json")
        try:
            with self.opener.open(request, timeout=30) as response:
                payload = response.read(4 * 1024 * 1024)
                return json.loads(payload) if payload else {}
        except (OSError, ValueError) as exc:
            raise ApiError("Mihomo request failed; check the local kernel and provider status.", 502) from exc

    def reload(self, path: Path, secret: str):
        self.request("/configs?force=true", secret, "PUT", {"path": str(path)})


class Manager:
    def __init__(self, config: Path, runtime: Mihomo):
        self.config = config.resolve(strict=True)
        self.runtime = runtime
        self.lock = threading.RLock()

    @contextlib.contextmanager
    def locked(self):
        with self.lock:
            fd = os.open(str(self.config) + ".submgr.lock", os.O_CREAT | os.O_RDWR, 0o600)
            with os.fdopen(fd, "a") as stream:
                fcntl.flock(stream, fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    fcntl.flock(stream, fcntl.LOCK_UN)

    def load(self):
        original = self.config.read_text(encoding="utf-8")
        return original, parse_config(original)

    @staticmethod
    def secret(data):
        value = data.get("secret")
        if not isinstance(value, str) or not value:
            raise ApiError("Configure a nonempty Mihomo controller secret first.", 503)
        return value

    def listing(self):
        with self.locked():
            original, data = self.load()
            online = True
            try:
                stats = self.runtime.request("/providers/proxies", self.secret(data)).get("providers", {})
            except ApiError:
                stats, online = {}, False
            result = []
            for name, provider in data.get("proxy-providers", {}).items():
                if not isinstance(name, str) or not isinstance(provider, dict):
                    continue
                state = stats.get(name, {})
                result.append({
                    "name": name,
                    "url": masked_url(provider.get("url", "")),
                    "type": provider.get("type", ""),
                    "count": len(state.get("proxies", [])),
                    "updatedAt": state.get("updatedAt"),
                })
            return {"providers": result, "kernelOnline": online, "revision": revision(original)}

    def apply(self, original: str, data: dict):
        candidate_text = yaml.safe_dump(data, allow_unicode=True, sort_keys=False)
        fd, name = tempfile.mkstemp(prefix=".submgr-candidate-", suffix=".yaml", dir=self.config.parent)
        candidate = Path(name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                stream.write(candidate_text)
            self.runtime.validate(candidate)
            if self.config.read_text(encoding="utf-8") != original:
                raise ApiError("Configuration changed externally; refresh and retry.", 409)
            backup = self.config.with_name(self.config.name + ".submgr-backup-" + secrets.token_hex(6))
            atomic_write(backup, original)
            atomic_write(self.config, candidate_text)
            secret = self.secret(data)
            try:
                self.runtime.reload(self.config, secret)
            except Exception as exc:
                atomic_write(self.config, original)
                try:
                    self.runtime.reload(self.config, self.secret(parse_config(original)))
                except Exception:
                    raise ApiError("Saved file restored, but kernel rollback is unconfirmed; check Mihomo.", 502) from exc
                raise ApiError("Reload failed; saved file and kernel rolled back.", 502) from exc
        finally:
            candidate.unlink(missing_ok=True)

    def change(self, action: str, payload: dict):
        name = checked_name(payload.get("name"))
        with self.locked():
            original, data = self.load()
            if payload.get("revision") != revision(original):
                raise ApiError("Configuration changed; refresh the list before editing.", 409)
            self.secret(data)
            providers = data.setdefault("proxy-providers", {})
            if action == "add":
                if name in providers:
                    raise ApiError("A provider with this name already exists.", 409)
                url = checked_url(payload.get("url"))
                if any(g.get("name") == name for g in data.get("proxy-groups", [])):
                    raise ApiError("Name conflicts with an existing proxy group.")
                interval = payload.get("interval", 86400)
                if type(interval) is not int or not 300 <= interval <= 2592000:
                    raise ApiError("Refresh interval must be 300-2592000 seconds.")
                groups = [g for g in data.get("proxy-groups", []) if g.get("type") in GROUP_TYPES]
                requested = payload.get("groups")
                if requested is not None:
                    if not isinstance(requested, list) or any(not isinstance(g, str) for g in requested):
                        raise ApiError("groups must be an array of group names.")
                    if set(requested) - {g.get("name") for g in groups}:
                        raise ApiError("Unknown or unsupported target proxy group.")
                    groups = [g for g in groups if g.get("name") in requested]
                if not groups:
                    raise ApiError("At least one compatible proxy group is required.")
                for group in groups:
                    uses = group.setdefault("use", [])
                    if not isinstance(uses, list):
                        raise ApiError("The proxy group's use field must be an array.")
                    if name not in uses:
                        uses.append(name)
                digest = hashlib.sha256(name.encode("utf-8")).hexdigest()[:24]
                providers[name] = {
                    "type": "http", "url": url, "interval": interval,
                    "path": "./providers/submgr-" + digest + ".yaml",
                    "health-check": {
                        "enable": True, "interval": 600,
                        "url": "https://www.gstatic.com/generate_204",
                    },
                }
            elif action == "remove":
                if name not in providers:
                    raise ApiError("Provider does not exist.", 404)
                del providers[name]
                for group in data.get("proxy-groups", []):
                    uses = group.get("use")
                    if isinstance(uses, list):
                        group["use"] = [item for item in uses if item != name]
                        if not group["use"]:
                            del group["use"]
            else:
                raise ApiError("Unknown operation.", 404)
            self.apply(original, data)
        return {"msg": "Subscription saved. Provider download/health is reported separately."}

    def refresh(self, payload):
        name = checked_name(payload.get("name"))
        with self.locked():
            _, data = self.load()
            if name not in data.get("proxy-providers", {}):
                raise ApiError("Provider does not exist.", 404)
            self.runtime.request(
                "/providers/proxies/" + urllib.parse.quote(name, safe=""),
                self.secret(data), "PUT",
            )
        return {"msg": "Subscription refresh completed."}


def load_token(path: Path) -> str:
    if path.is_symlink():
        raise ApiError("Token file must not be a symlink.")
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        if path.stat().st_mode & 0o077:
            raise ApiError("Token file must have mode 0600.")
    else:
        with os.fdopen(fd, "w", encoding="ascii") as stream:
            stream.write(secrets.token_urlsafe(32) + "\n")
    token = path.read_text(encoding="ascii").strip()
    if len(token) < 32:
        raise ApiError("Use a management token of at least 32 characters.")
    return token


def make_handler(manager: Manager, token: str, origins: set[str]):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass  # Request bodies, URLs and upstream errors must not enter logs.

        def reply(self, status, result):
            body = json.dumps(result, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            origin = self.headers.get("Origin")
            if origin in origins:
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Vary", "Origin")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
            self.end_headers()
            self.wfile.write(body)

        def guard(self, authenticate=True):
            port = self.server.server_address[1]
            if self.headers.get("Host") not in {f"127.0.0.1:{port}", f"localhost:{port}"}:
                raise ApiError("Invalid local Host header.", 403)
            if self.headers.get("Origin") is not None and self.headers["Origin"] not in origins:
                raise ApiError("This dashboard origin is not allowed.", 403)
            if authenticate:
                supplied = self.headers.get("Authorization", "")
                if not hmac.compare_digest(supplied.encode(), ("Bearer " + token).encode()):
                    raise ApiError("Enter the local subscription-manager token.", 401)

        def handle_api(self, preflight=False):
            try:
                self.guard(authenticate=not preflight)
                if preflight:
                    self.reply(200, {"ok": True})
                    return
                route = urllib.parse.urlsplit(self.path).path
                if self.command == "GET" and route == "/api/list":
                    result = manager.listing()
                elif self.command == "POST" and route in {"/api/add", "/api/remove", "/api/refresh"}:
                    if self.headers.get("Transfer-Encoding"):
                        raise ApiError("Chunked request bodies are not supported.")
                    if self.headers.get("Content-Type", "").split(";", 1)[0].strip() != "application/json":
                        raise ApiError("Send application/json.", 415)
                    try:
                        length = int(self.headers.get("Content-Length", "0"))
                    except ValueError as exc:
                        raise ApiError("Invalid request length.") from exc
                    if not 0 < length <= MAX_BODY:
                        raise ApiError("Request body is empty or too large.", 413)
                    self.connection.settimeout(10)
                    try:
                        payload = json.loads(self.rfile.read(length))
                    except (ValueError, UnicodeError) as exc:
                        raise ApiError("Invalid JSON body.") from exc
                    if not isinstance(payload, dict):
                        raise ApiError("Request must be a JSON object.")
                    if route == "/api/refresh":
                        result = manager.refresh(payload)
                    else:
                        result = manager.change(route.rsplit("/", 1)[1], payload)
                else:
                    raise ApiError("Unknown endpoint.", 404)
                self.reply(200, {"ok": True, **result})
            except ApiError as exc:
                self.reply(exc.status, {"ok": False, "msg": str(exc)})
            except Exception:
                self.reply(500, {"ok": False, "msg": "Operation failed. Inspect local configuration without sharing credentials."})

        def do_OPTIONS(self):
            self.handle_api(preflight=True)

        def do_GET(self):
            self.handle_api()

        def do_POST(self):
            self.handle_api()

    return Handler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--mihomo", required=True, help="Path to the Mihomo executable")
    parser.add_argument("--kernel-url", default="http://127.0.0.1:9098")
    parser.add_argument("--port", type=int, default=9099)
    parser.add_argument("--ui-origin", action="append", default=[])
    parser.add_argument("--token-file", type=Path)
    args = parser.parse_args()
    config = args.config.expanduser().resolve(strict=True)
    token_path = (args.token_file or config.parent / ".submgr-token").expanduser()
    origins = set(args.ui_origin or ["http://127.0.0.1:9098"])
    for origin in origins:
        parsed = urllib.parse.urlsplit(origin)
        if parsed.hostname not in {"127.0.0.1", "localhost", "::1"} or parsed.scheme not in {"http", "https"}:
            parser.error("UI origins must be explicit local HTTP(S) origins.")
    runtime = Mihomo(args.mihomo, config.parent, args.kernel_url)
    token = load_token(token_path)
    server = ThreadingHTTPServer(
        ("127.0.0.1", args.port), make_handler(Manager(config, runtime), token, origins)
    )
    print(f"Local subscription API listening on 127.0.0.1:{server.server_port}", flush=True)
    print(f"Management token file (0600): {token_path}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
