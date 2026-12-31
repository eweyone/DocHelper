"""Черновики проверяются с одноразовым ключом и локальной имитацией GitHub CLI."""
from contextlib import redirect_stdout
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

import publisher as p
import release_draft as draft
from docami.history import releases


class DraftTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.enterContext(redirect_stdout(StringIO()))
        self.key = Ed25519PrivateKey.generate()
        self.pub = self.key.public_key().public_bytes_raw()
        self.enterContext(patch.multiple(p, HOME=self.root, DIST=self.root, OUT=self.root/"transfer",
                                        RECEIPT=self.root/"verified.json", PUBLIC_KEY=self.root/"test.pub",
                                        keypair=lambda: self.key))
        p.PUBLIC_KEY.write_bytes(self.pub)
        exe = self.root/"app.exe"
        exe.write_bytes(b"test exe")
        p.record_build(exe)
        archive = self.enterContext(patch.object(draft, "CArchiveReader"))
        self.extract = archive.return_value.extract
        self.extract.side_effect = {r"config\docami-update.pub": self.pub,
                                    "CHANGELOG.md": draft.CHANGELOG.read_bytes()}.__getitem__
        self.remote = []
        self.actions = []
        self.enterContext(patch.object(draft.subprocess, "run", side_effect=self.cli))
        self.enterContext(patch.object(draft.shutil, "which", return_value="gh.exe"))

    def cli(self, cmd, **kwargs):
        _, command, *args = cmd
        def success(data):
            return subprocess.CompletedProcess(cmd, 0, json.dumps(data).encode(), b"")
        if command == "api":
            self.assertEqual(args[:2], ["--hostname", "github.com"])
            if args[2] == "repositories/1517774053":
                return success({"id": 1517774053, "full_name": "eweyone/Docami"})
            self.assertTrue(args[2].startswith("repos/eweyone/Docami/"))
            if args[2].endswith("git/ref/heads/main"):
                return success({"object": {"sha": "a"*40}})
            self.assertIn("releases?per_page=", args[2])
            return success(self.remote)

        self.assertEqual(command, "release")
        action, tag = args[:2]
        self.assertEqual(tag, "v"+draft.__version__)
        self.assertEqual(args[args.index("--repo")+1], "github.com/eweyone/Docami")
        self.assertNotIn("--clobber", args)
        files = args[2:args.index("--repo")]
        self.actions.append((action, files))
        if action == "create":
            self.assertIn("--draft", args)
            self.assertEqual(args[args.index("--target")+1], "a"*40)
            self.assertEqual(args[args.index("--notes-file")+1], "-")
            self.assertFalse(self.remote)
            self.remote.append(dict(draft=True, prerelease="--prerelease" in args, tag_name=tag,
                                    name=args[args.index("--title")+1], assets=[],
                                    body=kwargs["input"].decode("utf-8"), html_url="local"))
        else:
            self.assertEqual(action, "upload")
            self.assertTrue(self.remote[0]["draft"])
        for name in files:
            data = (Path(kwargs["cwd"])/name).read_bytes()
            self.remote[0]["assets"].append(dict(name=name, state="uploaded", size=len(data),
                                                  digest="sha256:" + sha256(data).hexdigest()))
        return success("local")

    def test_create_resume_and_repeat(self):
        p.main(["draft"])
        folder, = p.OUT.iterdir()
        release = p.metadata(folder, self.pub)[0]
        self.assertEqual(self.actions, [("create", [release.filename, "latest.json", "latest.sig"])])
        item, = self.remote
        self.assertEqual(item["prerelease"], "b" in p.__version__)
        self.assertEqual(item["name"], "Docami "+p.__version__)
        current = releases()[0]
        block = draft.CHANGELOG.read_text(encoding="utf-8-sig").split("\n## ")[1]
        self.assertEqual(item["body"], block.split("\n", 1)[1].strip())
        self.assertEqual(release.version, current.version)
        (folder/"private.txt").write_text("not an asset")
        item["assets"].pop()
        p.main(["draft"])
        self.assertEqual(self.actions[-1], ("upload", ["latest.sig"]))
        p.main(["draft"])
        self.assertEqual(len(self.actions), 2)
        self.assertEqual(list(p.OUT.iterdir()), [folder])

    def test_stable_release_stays_draft(self):
        with patch.object(p, "__version__", "1.0.0"), patch.object(draft, "__version__", "1.0.0"):
            p.record_build(p.DIST/"app.exe")
            p.main(["draft"])
        self.assertTrue(self.remote[0]["draft"])
        self.assertFalse(self.remote[0]["prerelease"])

    def test_no_published_or_conflicting_edits(self):
        p.main(["draft"])
        item, = self.remote
        item["draft"] = False
        with self.assertRaises(ValueError):
            p.main(["draft"])
        item["draft"] = True
        item["assets"][0]["digest"] = "wrong"
        with self.assertRaises(ValueError):
            p.main(["draft"])
        self.assertEqual(len(self.actions), 1)

    def test_reject_modified_package_before_network(self):
        folder = p.prepare()
        exe, = (folder/"releases").iterdir()
        with patch.object(draft, "gh") as run:
            self.extract.side_effect = lambda _: b"wrong key"
            with self.assertRaises(ValueError):
                p.main(["draft"])
            exe.write_bytes(b"tampered")
            with self.assertRaises(ValueError):
                p.main(["draft"])
            (folder/"latest.sig").write_bytes(bytes(64))
            with self.assertRaises(ValueError):
                p.main(["draft"])
            run.assert_not_called()

    def test_auth_failure_preserves_package(self):
        with patch.object(draft.subprocess, "run",
                          return_value=subprocess.CompletedProcess([], 4, b"", b"")):
            with self.assertRaisesRegex(ValueError, "gh auth login"):
                p.main(["draft"])
        package, = p.OUT.iterdir()
        self.assertFalse(self.actions)
        p.main(["draft"])
        self.assertEqual(list(p.OUT.iterdir()), [package])
