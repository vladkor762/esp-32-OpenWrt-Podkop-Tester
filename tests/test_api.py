"""Tests CGI authorization, route dispatch, and network error semantics with fake OpenWrt binaries."""
import json
import os
import pathlib
import subprocess
import tempfile
import unittest

API = pathlib.Path(__file__).parents[1] / "router" / "testertool.cgi"
MOCK = {
    "uci": 'case "$*" in *sing-box.main.conffile) [ -n "$MOCK_CONFIG" ] && echo "$MOCK_CONFIG";; *) exit 1;; esac',
    "nft": '[ "${MOCK_ACTIVE:-1}" = 1 ]',
    "pidof": '[ "${MOCK_ACTIVE:-1}" = 1 ]',
    "ubus": 'echo \'{"up": true, "l3_device":"wan0"}\'',
    "ip": 'echo "1.1.1.1 dev wan0 src 100.64.1.2"',
    "ping": '[ "${MOCK_WAN:-1}" = 1 ]',
    "init": '[ "$1" = enabled ] || printf "%s" "$1" > "$ROOT/action"; exit 0',
    "curl": """IFS= read -r header
    [ -z "$MOCK_HEADER" ] || [ "$header" = "Authorization: Bearer $MOCK_HEADER" ] || exit 22
    [ -z "$MOCK_ENDPOINT" ] || case "$*" in *"$MOCK_ENDPOINT"*) :;; *) exit 22;; esac
    case "$*" in
      *dont-leak-test-secret*) exit 22;;
      */proxies/main-1-out/delay*) [ "${MOCK_DELAY:-1}" = 1 ] || exit 22; echo '{"delay":84}';;
      */proxies) [ -z "$MOCK_DOWN" ] || exit 22
        if [ -n "$MOCK_PROXIES" ]; then printf '%s\\n' "$MOCK_PROXIES"; exit; fi; echo '{"proxies":{"main-urltest-out":{"now":"main-1-out","all":["main-1-out","main-2-out"]}}}';;
      *) exit 22;;
    esac""",
    "logread": """[ -z "$MOCK_EMPTY" ] || exit 0; printf '%s\n' 'Mon Dec 21 15:00:00 2026 daemon.err sing-box: vless://dont-leak'""",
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
        script = script.replace("cfg=/etc/testertool", f"cfg={self.root}")
        script = script.replace("init=/etc/init.d/podkop", f"init={self.root}/bin/init")
        script = script.replace("/tmp/testertool-action.lock", str(self.root / "lock"))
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


    def test_running_config_port_and_secret(self):
        path = self.root / "sing-box.json"
        path.write_text(json.dumps({"experimental": {"clash_api": {
            "external_controller": "0.0.0.0:19990", "secret": "dont-leak-test-secret"
        }}}))
        result = self.ask("op=nodes", MOCK_CONFIG=str(path),
                          MOCK_ENDPOINT="http://127.0.0.1:19990", MOCK_HEADER="dont-leak-test-secret")
        self.assertEqual(result[0], 200)
        self.assertNotIn("dont-leak-test-secret", json.dumps(result[1]))

    def test_unsafe_listener_and_secret(self):
        path = self.root / "sing-box.json"
        for endpoint, secret in [("1.1.1.1:9090", "valid"), ("127.00.0.1:9090", "valid"),
                                 ("127.0.0.1:0", "valid"), ("127.0.0.1:99999", "valid"),
                                 ("[::1]:9090", "valid"), ("127.0.0.1:9090", "bad\nheader")]:
            with self.subTest(endpoint=endpoint):
                path.write_text(json.dumps({"experimental": {"clash_api": {
                    "external_controller": endpoint, "secret": secret
                }}}))
                status, data = self.ask("op=nodes", MOCK_CONFIG=str(path))
                self.assertEqual((status, data.get("error")), (503, "clash_config_invalid"))

    def test_group_discovery(self):
        data = {"GLOBAL": {"type": "URLTest", "all": ["dont-use"]},
                "alt": {"type": "URLTest", "all": ["main-1-out"]}}
        args = lambda: {"MOCK_PROXIES": json.dumps({"proxies": data})}
        self.assertEqual(self.ask("op=nodes", **args())[1]["nodes"], [{"name": "main-1-out", "ms": None}])
        self.assertEqual(self.ask("op=active", **args())[1].get("error"), "no_active_node")
        data["second"] = {"type": "url-test", "all": []}
        self.assertEqual(self.ask("op=nodes", **args())[1].get("error"), "clash_group_ambiguous")
        (self.root / "urltest_group").write_text("alt\n")
        self.assertEqual(self.ask("op=nodes", **args())[0], 200)
        (self.root / "urltest_group").unlink()
        del data["alt"], data["second"]
        self.assertEqual(self.ask("op=nodes", **args())[1].get("error"), "clash_group_unavailable")

    def test_node_tags_without_regex(self):
        data = {"proxies": {"fallback": {"type": "URL_Test", "now": "main-1-out",
                "all": ["main-1-out", "ok_node.2", "", "a" * 64, "кириллица",
                        "newline\n", "bad/slash", "with space", 8, None]}}}
        opts = {"MOCK_PROXIES": json.dumps(data)}
        self.assertEqual(self.ask("op=nodes", **opts)[1], {"ok": True, "active": "main-1-out",
                         "nodes": [{"name": "main-1-out", "ms": None}, {"name": "ok_node.2", "ms": None}]})
        self.assertEqual(self.ask("op=active", **opts)[1]["ms"], 84)
        data["proxies"]["fallback"]["now"] = "bad/slash"
        self.assertEqual(self.ask("op=active", MOCK_PROXIES=json.dumps(data))[1]["error"], "no_active_node")

    def test_transport_and_invalid_json(self):
        self.assertEqual(self.ask("op=nodes", MOCK_DOWN="1")[1].get("error"), "clash_unavailable")
        self.assertEqual(self.ask("op=nodes", MOCK_PROXIES="not-json")[1].get("error"), "clash_response_invalid")

    def test_source_subnet(self):
        f = self.root / "source_subnet"
        f.write_text("192.168.10.32/27\n")
        for src, code in [("192.168.10.33", 200), ("192.168.10.63", 200),
                          ("192.168.10.31", 403), ("192.168.10.64", 403),
                          ("192.168.10.003", 403), ("::ffff:192.168.10.33", 403), ("", 403)]:
            with self.subTest(src=src):
                self.assertEqual(self.ask("op=status", REMOTE_ADDR=src)[0], code)
        for cidr in ("192.168.0.0/0", "192.168.0.0/33", "192.168.0.0", "garbage"):
            f.write_text(cidr + "\n")
            self.assertEqual(self.ask("op=status", REMOTE_ADDR="192.168.10.33")[0], 403)

    def test_empty_logs_are_success(self):
        self.assertEqual(self.ask("op=proxylog", MOCK_EMPTY="1"), (200, {"ok": True, "lines": []}))

if __name__ == "__main__":
    unittest.main()

