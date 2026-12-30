"""Run with python3 -B tests/deploy.py. Uses only temporary files and mocks."""

import json
import os
import shutil
import subprocess as sp
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

skill = Path(__file__).resolve().parents[1] / "skills/vps-isp"
sys.path.insert(0, str(skill / "scripts"))
import vps_isp as v


class TestDeployment(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        old = os.umask(0o077)
        self.addCleanup(os.umask, old)
        self.d = {
            "host": "1.1.1.1",
            "gateway": "gateway.example.com",
            "kind": "https",
            "gateway_port": 8443,
            "user": "demo",
            "password": "fake:$@%/中文",
            "id": "a" * 32,
            "port": 18443,
        }
        self.template = json.loads((skill / "assets/server.json").read_text())
        self.patch(v, "ROOT", self.path / "test")
        self.patch(v, "UNIT", self.path / "test.service")
        self.patch(v, "choose", lambda: 18443)
        self.patch(v.socket, "gethostbyname", lambda host: "8.8.8.8")
        self.patch(v, "fetch", self.fetch)
        self.patch(v, "probe", lambda folder, expected: None)
        self.real = v.run
        self.calls = []
        self.patch(v, "run", self.run_fake)

    def patch(self, obj, key, value):
        p = patch.object(obj, key, value)
        p.start()
        self.addCleanup(p.stop)

    def fetch(self, folder, arch):
        shutil.copy(shutil.which("sing-box"), folder / "sing-box")

    def run_fake(self, *cmd, **kwargs):
        if cmd[0] in ("systemctl", "systemd-analyze"):
            self.calls.append(cmd)
            if cmd[1] == "show":
                return b"loaded" if v.UNIT.exists() else b"not-found"
            return b""
        return self.real(*cmd, **kwargs)

    def install(self):
        return v.install(self.d, self.template, "arm64")

    def test_install_recover_undo(self):
        out = self.install()
        self.assertEqual(out, v.owned(self.d["id"]))
        self.assertNotIn("fake", json.dumps(out))
        self.assertEqual((v.ROOT / "server.json").stat().st_mode & 0o777, 0o600)
        self.assertEqual(len(out["proxies"][0]["fingerprint"]), 64)
        self.assertEqual(self.calls[-1][1], "enable")
        with self.assertRaises(ValueError):
            v.owned("b" * 32)
        with self.assertRaises(ValueError):
            self.install()
        v.undo(True, [v.ROOT / f for f in (*v.FILES, "receipt")])
        self.assertFalse(v.ROOT.exists() or v.UNIT.exists())

    def test_transports(self):
        v.keypair(self.path)
        for kind in ("https", "http", "socks5"):
            d = dict(self.d, kind=kind, allow_plain=True)
            v.validate(d)
            cfg = v.settings(self.template, d, "8.8.8.8", 18443, "demo")
            self.assertEqual(cfg["dns"]["servers"][0]["detour"], "isp")
            self.assertEqual([o["tag"] for o in cfg["outbounds"]], ["isp"])
            path = self.path / "candidate.json"
            path.write_text(json.dumps(cfg))
            self.real("sing-box", "check", "-D", self.path, "-c", path)

    def test_pin_ownership(self):
        self.install()
        v.UNIT.write_text("changed")
        with self.assertRaises(ValueError):
            v.owned(self.d["id"])

    def test_reject(self):
        for change in (
            {"kind": "http"},
            {"kind": "socks5"},
            {"gateway": "localhost"},
            {"host": "127.0.0.1"},
            {"gateway": "169.254.169.254"},
            {"gateway_port": 65536},
            {"gateway_port": True},
            {"password": "bad\nvalue"},
            {"expected": "10.0.0.1"},
        ):
            with self.assertRaises(ValueError):
                v.validate(dict(self.d, **change))

    def test_probe_failure(self):
        self.patch(v, "probe", lambda *args: v.require(False, "mock"))
        with self.assertRaises(ValueError):
            self.install()
        self.assertIn(("systemctl", "disable", "--now", v.UNIT.name), self.calls)
        self.assertFalse(v.UNIT.exists() or v.ROOT.exists())

    def test_no_overwrite(self):
        v.UNIT.write_text("existing")
        with self.assertRaises(ValueError):
            self.install()
        self.assertEqual(v.UNIT.read_text(), "existing")
        self.assertFalse(v.ROOT.exists())

    def test_private_file(self):
        path = self.path / "receipt"
        v.write_private(path, {"ok": True})
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        with self.assertRaises(FileExistsError):
            v.write_private(path, {})

    def test_port(self):
        with patch.object(v, "available", side_effect=[False, True]):
            self.assertEqual(self.original_choose(), 18443)

    def test_changed_dir(self):
        self.install()
        (v.ROOT / "unrelated").write_text("keep")
        with self.assertRaises(ValueError):
            v.undo(True, [v.ROOT / f for f in (*v.FILES, "receipt")])
        self.assertTrue(v.UNIT.exists() and (v.ROOT / "receipt").exists())

    def test_missing_unit_status(self):
        def missing(*cmd):
            raise sp.CalledProcessError(4, cmd, output=b"not-found\n")

        self.patch(v, "run", missing)
        v.free_install()

    def test_cli(self):
        # Simulate the local user, deliberately omit a real SSH connection.
        def send(target, port, data):
            if data["action"] == "plan":
                return {"port": 18443, "arch": "arm64"}
            if data["action"] == "install":
                return v.install(data, data["template"], "arm64")
            return v.owned(data["id"])

        self.patch(v, "transport", send)
        self.patch(
            sys,
            "argv",
            ["vps_isp.py", "install", self.d["host"], "--output", str(self.path)],
        )
        with (
            patch("sys.stdin.isatty", return_value=True),
            patch(
                "builtins.input",
                side_effect=["https", "gateway.example.com", "8443", "", "", "INSTALL"],
            ),
            patch("getpass.getpass", side_effect=["demo", "fake"]),
        ):
            v.main()
        client = self.path / self.d["host"] / "client.yaml"
        self.assertNotIn("fake", client.read_text())
        sys.argv[1] = "recover"
        v.main()
        self.assertEqual(
            next(client.parent.glob("recovered*.yaml")).read_bytes(),
            client.read_bytes(),
        )

    def test_wrong_ssh(self):
        def fake(cmd, **kw):
            self.assertNotIn("input", kw)
            return sp.CompletedProcess(cmd, 0, b"hostname 8.8.8.8\nuser root\n")

        self.patch(sp, "run", fake)
        with self.assertRaises(ValueError):
            v.transport("example.invalid", 22, self.d)

    def test_transport(self):
        original = sp.run

        def fake(cmd, **kw):
            self.assertNotIn("fake", str(cmd))
            self.assertIn("StrictHostKeyChecking=yes", cmd)
            if "-G" in cmd:
                return sp.CompletedProcess(cmd, 0, b"hostname 1.1.1.1\nuser root\n")
            # Exercise the actual loader with a harmless replacement for remote().
            return original(
                [
                    "sh",
                    "-c",
                    cmd[-1].replace(
                        ";report()",
                        ';print(json.dumps({"ok":json.load(sys.stdin)["action"]}))',
                    ),
                ],
                **kw,
            )

        self.patch(sp, "run", fake)
        self.assertEqual(
            v.transport("example.invalid", 22, dict(self.d, action="plan")), "plan"
        )

    original_choose = staticmethod(v.choose)


if __name__ == "__main__":
    unittest.main()
