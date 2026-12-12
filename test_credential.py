"""In-memory examples only. Never use the actual note, account or desktop credential in tests."""
import io
import json
import os
import secrets
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from records import Invalid
from github_api import GitHub


def example():
    return b"github_" + b"pat_" + secrets.token_hex(40).encode("ascii")


def note(value):
    return io.BytesIO(b"## GitHub token\nother: " + example() +
                      "\nSPEC_TRACKER_GITHUB_TOKEN：".encode() + value + b"\n")


class CredentialTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "specs.db"

    def test_ambiguous_or_missing(self):
        from github_api import import_credential
        duplicate = note(example()).getvalue() + b"SPEC_TRACKER_GITHUB_TOKEN: " + example()
        for doc in [note(b"").getvalue(), duplicate, b"## Other\nSPEC_TRACKER_GITHUB_TOKEN: " + example(),
                    b"## GitHub token\nOTHER_SPEC_TRACKER_GITHUB_TOKEN: " + example(),
                    note(example() + b" " + example()).getvalue()]:
            with patch("github_api.HTTPSConnection") as request:
                with self.assertRaisesRegex(Invalid, "唯一"):
                    import_credential(io.BytesIO(doc), self.db, "sample")
                request.assert_not_called()
            self.assertEqual([], list(self.db.parent.iterdir()))

    def test_protect_and_reopen(self):
        from github_api import import_credential
        sample = example()
        with github(sample), patch.dict(os.environ, {"GH_TOKEN":"stale", "SPEC_TRACKER_GITHUB_TOKEN":"stale"}):
            import_credential(note(sample), self.db, "sample")
            files = list(self.db.parent.iterdir())
            self.assertEqual(["specs.github.dpapi"], [file.name for file in files])
            self.assertFalse(sample in files[0].read_bytes(), "plaintext storage")
            with self.assertRaises(Invalid):
                import_credential(note(sample), self.db, "different")
            self.assertEqual(["sample/alpha"], GitHub(db=self.db).owned())
            files[0].write_bytes(b"corrupt")
            with self.assertRaisesRegex(Invalid, "加密凭据"):
                GitHub(db=self.db).owned()

    def test_error_does_not_expose_or_replace(self):
        from github_api import import_credential
        sample = example()
        with github(sample):
            import_credential(note(sample), self.db, "sample")
        for opts in ({"status":401}, {"echo":True}):
            replacement = example()
            with github(replacement, **opts):
                with self.assertRaises(Invalid) as error:
                    import_credential(note(replacement), self.db, "sample")
                self.assertFalse(replacement in str(error.exception).encode())
            with github(sample):
                self.assertEqual("sample", GitHub(db=self.db).login())
        with github(sample, echo=True):
            with self.assertRaises(Invalid):
                GitHub(db=self.db).get("https://github.com/sample/alpha/issues/1")

    def test_import_cli_and_sync(self):
        import tracker
        from contextlib import redirect_stdout
        from service import Desk
        from records import Ledger
        sample = example()
        output = io.StringIO()
        argv = ["tracker.py", "--db", str(self.db), "import-token", "--source", "synthetic.md", "--owner", "sample"]
        open_original = Path.open

        def opener(path, *args, **kwargs):
            if path == Path("synthetic.md"):
                return note(sample)
            return open_original(path, *args, **kwargs)

        with github(sample), patch("sys.argv", argv), patch.object(Path, "open", opener), redirect_stdout(output):
            result = tracker.main()
        self.assertEqual({"status":"encrypted"}, result)
        self.assertFalse(sample in output.getvalue().encode())
        with github(sample):
            result = Desk(Ledger(self.db), GitHub(db=self.db)).sync()
        self.assertEqual((["sample/alpha"], 0), (result["scanned"], result["errors"]))
        self.assertFalse(sample in json.dumps(result).encode())

    def test_desktop_entry_rejects_damage(self):
        import subprocess
        import sys
        import time
        from http.client import HTTPConnection
        self.db.with_suffix(".github.dpapi").write_bytes(b"invalid")
        port = self.db.with_suffix(".port")
        process = subprocess.Popen([sys.executable, "-B", "tracker.py", "--db", str(self.db),
                                    "serve", "--port-file", str(port), "--instance-id", "test-locked"],
                                   env={k:v for k,v in os.environ.items() if k not in (
                                       "SPEC_TRACKER_GITHUB_TOKEN", "GH_TOKEN", "GITHUB_TOKEN")})
        try:
            end = time.monotonic() + 60
            while not port.exists() and process.poll() is None and time.monotonic() < end:
                time.sleep(.1)
            self.assertTrue(port.exists())
            number = json.loads(port.read_text(encoding="utf8"))["port"]

            def post(action):
                conn = HTTPConnection("127.0.0.1", number, timeout=15)
                try:
                    conn.request("POST", "/api/" + action, "{}", {"Content-Type":"application/json"})
                    return json.loads(conn.getresponse().read())
                finally:
                    conn.close()

            result = post("sync")
            self.assertEqual({"saved":True}, post("exit"))
            self.assertEqual(0, process.wait(10))
            self.assertIn("加密凭据", result["message"])
            self.assertEqual((0, 1), (result["done"], result["errors"]))
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(15)


def github(expected, status=200, echo=False):
    """Emulate only the public HTTPS transport, without recording request values."""
    class Transport:
        def __init__(self, host, timeout):
            if host != "api.github.com":
                raise AssertionError("unexpected origin")

        def request(self, method, path, headers):
            if method != "GET" or headers["Authorization"] != b"Bearer " + expected:
                raise AssertionError("unexpected method or credential source")
            self.path = path

        def getresponse(self):
            self.status = status
            return self

        def read(self, size):
            if echo:
                return b'{"login":"' + expected + b'"}'
            if self.path == "/user":
                return b'{"login":"sample"}'
            if self.path.startswith("/user/repos?"):
                return b'[{"full_name":"sample/alpha"}]'
            if self.path.startswith("/repos/sample/alpha/issues?"):
                return b'[]'
            raise AssertionError("unexpected request")

        def close(self):
            pass

    return patch("github_api.HTTPSConnection", Transport)
