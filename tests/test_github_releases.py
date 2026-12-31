"""Имитация HTTPS. Все запросы перехватываются до открытия сокета."""
from dataclasses import asdict, replace
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.request import Request

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from docami import github_releases as gh, updates as u


class Response(BytesIO):
    status = 200


class GitHubTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cache = Path(tmp.name) / "updates"
        self.key = Ed25519PrivateKey.generate()
        self.public = self.key.public_key().public_bytes_raw()
        self.source = u.source_path()
        self.content = b"example exe"
        self.release = u.Release(12, "0.4.3b", len(self.content), sha256(self.content).hexdigest(),
                                 "Исправлены ошибки")
        self.repo = "eweyone/Docami"
        self.base = "https://github.com/eweyone/Docami/releases/download/v0.4.3b/"
        self.files = {}
        self.urls = []
        self.enterContext(patch("urllib.request.OpenerDirector.open", side_effect=self.request))
        self.publish(self.release)

    def publish(self, release, beta=True):
        raw = json.dumps(asdict(release)).encode()
        files = {"latest.json": raw, "latest.sig": self.key.sign(raw), release.filename: self.content}
        self.files.update({self.base + k: v for k, v in files.items()})
        self.item = dict(tag_name="v0.4.3b", published_at="2026-12-30T12:00:00Z",
                         draft=False, prerelease=beta,
                         assets=[dict(name=k, state="uploaded", browser_download_url=self.base+k)
                                 for k in files])

    def request(self, req, timeout):
        self.assertEqual(req.get_method(), "GET")
        self.assertIsNone(req.data)
        self.assertFalse(req.has_header("Authorization"))
        self.assertIn("Docami", req.get_header("User-agent"))
        self.assertEqual(timeout, 20)
        url = req.full_url
        self.urls.append(url)
        if url == gh.API + gh.LOOKUP:
            return Response(json.dumps({"id":1517774053, "full_name":self.repo}).encode())
        releases = gh.API + f"repos/{self.repo}/releases"
        if url == releases + "?per_page=20":
            data = [dict(self.item, draft=True, published_at="2027", assets=[]),
                    dict(self.item, published_at="2025", assets=[]), self.item]
            return Response(json.dumps(data).encode())
        if url == releases + "/latest":
            return Response(json.dumps(self.item).encode())
        return Response(self.files[url])

    def check(self, current="0.4.2b"):
        return u.check(self.source, self.cache, self.public, current)

    def test_beta_and_pinned_download(self):
        self.assertEqual(self.check(), self.release)
        self.assertEqual(self.urls, [gh.API + gh.LOOKUP, "https://api.github.com/repos/eweyone/Docami/releases?per_page=20",
                                     self.base+"latest.json", self.base+"latest.sig"])
        self.item["tag_name"] = "v2"
        u.download(self.source, self.cache, self.release)
        self.assertEqual(self.urls[-1], self.base + self.release.filename)
        self.assertEqual(u.staged(self.cache, self.public, "0.4.2b"), self.release)

    def test_progress_matches_actual_bytes_and_cache(self):
        self.content = bytes(180001)
        release = replace(self.release, size=len(self.content), sha256=sha256(self.content).hexdigest())
        self.publish(release)
        self.check()
        with patch.object(u, "report") as progress:
            u.download(self.source, self.cache, release)
            snapshots = [item.args[1:] for item in progress.call_args_list if len(item.args) == 4]
            self.assertEqual(snapshots[0], (0, release.size, "МБ"))
            self.assertEqual(snapshots[1], (65536, release.size, "МБ"))
            self.assertEqual(snapshots[2], (131072, release.size, "МБ"))
            self.assertEqual(snapshots[-1], (release.size, release.size, "МБ"))
            requests = len(self.urls)
            u.download(self.source, self.cache, release)
            self.assertEqual(len(self.urls), requests)
            self.assertEqual(progress.call_args.args[1:], snapshots[-1])

    def test_renamed_repo(self):
        self.repo = "eweyone/AnotherName"
        self.base = f"https://github.com/{self.repo}/releases/download/v0.4.3b/"
        self.publish(self.release)
        self.assertEqual(self.check(), self.release)
        self.assertIn("repos/eweyone/AnotherName/", self.urls[1])
        for data in ({"id":1, "full_name":self.repo}, {"id":1517774053,"full_name":"other/Docami"},
                     {"id":1517774053,"full_name":"eweyone/../elsewhere"}):
            with patch.object(gh, "read_url", return_value=json.dumps(data)), self.assertRaises(u.UpdateError):
                self.check()

    def test_stable_and_beta_channels(self):
        self.assertIsNone(self.check("0.4.2"))
        self.assertEqual(self.urls, [gh.API + gh.LOOKUP, gh.API+"repos/eweyone/Docami/releases/latest"])
        self.item["prerelease"] = False
        with self.assertRaises(u.UpdateError):
            self.check("0.4.2")
        stable = replace(self.release, version="0.4.3")
        self.publish(stable, False)
        self.assertEqual(self.check("0.4.2"), stable)
        self.assertEqual(self.check("0.4.3b"), stable)
        self.assertIsNone(self.check("0.4.3"))

    def test_no_releases_and_failures(self):
        with patch.object(gh, "read_url", side_effect=[json.dumps({"id":1517774053,"full_name":self.repo}), "[]"]):
            self.assertIsNone(self.check())
        for data in [b"{}", b"invalid json", b"x" * (gh.MAX_RESPONSE+1)]:
            with patch("urllib.request.OpenerDirector.open", return_value=Response(data)):
                with self.assertRaises(u.UpdateError):
                    self.check()
        for error in [URLError("offline"), TimeoutError()] + [
                HTTPError(gh.API, code, "test", {}, BytesIO()) for code in (404, 403, 429, 500)]:
            with patch("urllib.request.OpenerDirector.open", side_effect=error):
                with self.assertRaises(u.UpdateError):
                    self.check()
        self.assertFalse(self.cache.exists())

    def test_invalid_assets(self):
        for i in range(3):
            with self.subTest(asset=i):
                self.publish(self.release)
                self.item["assets"][i]["browser_download_url"] = "https://example.invalid/other"
                with self.assertRaises(u.UpdateError):
                    self.check()
        for name, data in [("latest.sig", bytes(64)), ("latest.sig", bytes(65)),
                           ("latest.json", bytes(u.MAX_METADATA+1))]:
            self.publish(self.release)
            self.files[self.base+name] = data
            with self.assertRaises(u.UpdateError):
                self.check()
        self.assertFalse(self.cache.exists())

    def test_redirect_policy(self):
        handler = gh.AssetRedirect()
        req = Request(self.base+"latest.sig")
        for url in ("http://github.com/x", "https://github.com.example.invalid/x",
                    "https://other.invalid/x", "https://user@github.com/x"):
            with self.assertRaises(u.UpdateError):
                handler.redirect_request(req, None, 302, "", {}, url)
        url = "https://release-assets.githubusercontent.com/github-production-release-asset/x"
        self.assertEqual(handler.redirect_request(req, None, 302, "", {}, url).full_url, url)

    def test_incomplete_or_corrupt_exe(self):
        release = self.check()
        for data in [b"bad", b"x"*len(self.content), self.content+b"x"]:
            self.files[self.base+release.filename] = data
            with self.assertRaises(u.UpdateError):
                u.download(self.source, self.cache, release)
            self.assertFalse((self.cache/"candidate.exe").exists())
