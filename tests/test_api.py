"""Tests CGI authorization, route dispatch, and network error semantics with fake OpenWrt binaries."""
import json
import os
import pathlib
import subprocess
import tempfile
import unittest

API = pathlib.Path(__file__).parents[1] / "router" / "cudy-api.cgi"
MOCK = {
    "uci": "exit 1",
    "nft": '[ "${MOCK_ACTIVE:-1}" = 1 ]',
    "pidof": '[ "${MOCK_ACTIVE:-1}" = 1 ]',
    "ubus": 'echo \'{"up": true, "l3_device":"wan0"}\'',
    "ip": 'echo "1.1.1.1 dev wan0 src 100.64.1.2"',
    "ping": '[ "${MOCK_WAN:-1}" = 1 ]',
    "init": '[ "$1" = enabled ] || printf "%s" "$1" > "$ROOT/action"; exit 0',
    "curl": """case "$*" in
      */proxies/main-1-out/delay*) [ "${MOCK_DELAY:-1}" = 1 ] || exit 22; echo '{"delay":84}';;
      */proxies) echo '{"proxies":{"main-urltest-out":{"now":"main-1-out","all":["main-1-out","main-2-out"]}}}';;
      *) exit 22;;
    esac""",
    "logread": """printf '%s\n' 'Mon Dec 21 15:00:00 2026 daemon.err sing-box: vless://dont-leak'""",
}

class APIProbe(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.temp.name)
        (self.root / "bin").mkdir()
        for name, body in MOCK.items():
            f = self.root / "bin" / name
            f.write_text("#!/bin/sh\n" + body + "\n")
            f.chmod(0o700)
        self.token = "a" * 64
        (self.root / "token").write_text(self.token + "\n")
        (self.root / "ip").write_text("192.168.2.1\n")
        script = API.read_text().replace("PATH=/usr", f"PATH={self.root}/bin:/usr", 1)
        script = script.replace("cfg=/etc/cudy-remote", f"cfg={self.root}")
        script = script.replace("init=/etc/init.d/podkop", f"init={self.root}/bin/init")
        script = script.replace("/tmp/cudy-remote.lock", str(self.root / "lock"))
        self.script = self.root / "test.cgi"
        self.script.write_text(script)

    def tearDown(self):
        self.temp.cleanup()

    def ask(self, query, method="GET", token=None, **extra):
        env = dict(os.environ, QUERY_STRING=query, REQUEST_METHOD=method,
                   ROOT=str(self.root), HTTP_AUTHORIZATION="Bearer " + (self.token if token is None else token), **extra)
        out = subprocess.check_output(["sh", self.script], env=env, text=True)
        headers, body = out.split("\n\n", 1)
        return int(headers.split()[1]), json.loads(body)

    def test_bad_key_is_refused(self):
        self.assertEqual(self.ask("op=status", token="wrong")[0], 401)
        self.assertEqual(self.ask("op=stop", "POST", token="wrong")[0], 401)
        self.assertFalse((self.root / "action").exists())

    def test_mutation_requires_post(self):
        self.assertEqual(self.ask("op=enable")[0], 404)
        self.assertEqual(self.ask("op=enable", "POST")[0], 200)
        self.assertEqual((self.root / "action").read_text(), "enable")

    def test_state_separates_wan_services(self):
        self.assertEqual(self.ask("op=status", MOCK_ACTIVE="0")[1],
                         dict(ok=True, podkop=False, box=False, enabled=True))
        self.assertEqual(self.ask("op=wan", MOCK_WAN="0")[1], dict(ok=True, up=False))
        self.assertEqual(self.ask("op=wan")[1], dict(ok=True, up=True))

    def test_active_delay_and_failed_response(self):
        self.assertEqual(self.ask("op=active")[1], dict(ok=True, name="main-1-out", ms=84))
        self.assertEqual(self.ask("op=active", MOCK_DELAY="0")[1]["ms"], None)
        self.assertEqual(self.ask("op=delay&id=../admin")[0], 400)
        self.assertEqual(self.ask("op=delay&id=not-in-group")[0], 404)

    def test_logs_not_secrets(self):
        status, data = self.ask("op=proxylog")
        self.assertEqual(status, 200)
        self.assertEqual(data["lines"], ["15:00:00 sing-box ERROR"])

if __name__ == "__main__":
    unittest.main()
