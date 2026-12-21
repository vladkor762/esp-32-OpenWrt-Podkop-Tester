"""Exercise the actual installer/ctl shell scripts in a simulated OpenWrt filesystem."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

ROUTER = Path(__file__).parents[1] / "router"
TARGETS = (
    "/usr/libexec/rpcd/openwrt-pult",
    "/usr/share/luci/menu.d/luci-app-openwrt-pult.json",
    "/usr/share/rpcd/acl.d/luci-app-openwrt-pult.json",
    "/www/luci-static/resources/view/openwrt-pult/settings.js",
)
TEST_PATHS = ("/etc/", "/usr/libexec/", "/usr/sbin/openwrt-pultctl", "/usr/share/", "/www/luci-static/", "/var/lock/", "/tmp/luci-indexcache")
IP = "192.168.2.1"


class InstallWithMocks(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.stage = self.root / "source"
        self.stage.mkdir()
        self.bin = self.root / "bin"
        self.bin.mkdir()
        for parts in ("etc/init.d", "usr/sbin", "usr/share/luci/menu.d", "var/lock", "tmp"):
            (self.root / parts).mkdir(parents=True)
        for file in ("install.sh", "pult-common.sh", "openwrt-pultctl", "uninstall.sh"):
            source = (ROUTER / file).read_text()
            source = re.sub("|".join(map(re.escape, TEST_PATHS)), lambda m: str(self.root) + m[0], source)
            source = source.replace("PATH=/usr", f"PATH={self.bin}:/usr")
            (self.stage / file).write_text(source)
        (self.stage / "cudy-api.cgi").write_text("#!/bin/sh\n")
        for path in TARGETS:
            stage_file = Path(str(self.stage / "luci-root") + str(self.root) + path)
            stage_file.parent.mkdir(parents=True, exist_ok=True)
            real = Path(str(ROUTER / "luci-root") + path)
            contents = real.read_text()
            if "libexec/rpcd/" in path:
                contents = re.sub("|".join(map(re.escape, TEST_PATHS)), lambda m: str(self.root) + m[0], contents)
                contents = contents.replace("PATH=/usr", f"PATH={self.bin}:/usr")
            stage_file.write_text(contents)
        self.fixture(self.stage / "cudy-remote.init", """
case "$1" in
 start) touch "$ROOT/running";;
 stop) rm -f "$ROOT/running";;
 enable) touch "$ROOT/enabled";;
 disable) rm -f "$ROOT/enabled";;
esac
""")
        self.fixture(self.root / "etc/init.d/podkop", 'exit 0')
        self.fixture(self.root / "etc/init.d/rpcd", '[ "${RPC_FAIL:-0}" = 0 ]')
        fixtures = {
            "id": "echo 0",
            "uci": """case "$*" in
 *'show network') printf '%s\\n' network.lan=interface network.guest=interface network.wan=interface;;
 *'show wireless') printf '%s\\n' 'wireless.@wifi-iface[0]=wifi-iface';;
 *'get wireless.@wifi-iface[0].mode') echo ap;;
 *'get wireless.@wifi-iface[0].device') echo radio0;;
 *'get wireless.radio0.band') echo 2g;;
 *'get wireless.@wifi-iface[0].network') echo lan;;
 *'get wireless.@wifi-iface[0].ssid') echo 'Test-2G';;
 *network.lan.proto|*network.guest.proto|*network.wan.proto) echo static;;
 *) exit 1;; esac""",
            "ubus": """
case "$*" in
 *network.interface.lan*) echo '{"up":true,"ipv4-address":[{"address":"192.168.2.1","mask":24}]}';;
 *network.interface.guest*) echo '{"up":true,"ipv4-address":[{"address":"192.168.3.1","mask":28}]}';;
 *) exit 1;;
esac""",
            "curl": """
IFS= read -r h
grep -qx 'header = "Authorization: Bearer '$(cat "$ROOT/etc/cudy-remote/token")'"' <<END || exit 22
$h
END
[ -f "$ROOT/running" ] || exit 1
[ "${PROBE_FAIL:-0}" = 0 ] || exit 22
echo '{"ok":true}'""",
            "uhttpd": "exit 0",
            "nft": "exit 0",
            "ping": "exit 0",
            "ip": "exit 0",
            "sleep": "exit 0",
        }
        for name, body in fixtures.items():
            self.fixture(self.bin / name, body)

    def tearDown(self):
        self.temp.cleanup()

    @staticmethod
    def fixture(path, body):
        path.write_text("#!/bin/sh\n" + body + "\n")
        path.chmod(0o755)

    def run_script(self, f, *args, **env):
        return subprocess.run(["sh", f, *args], cwd=self.stage, text=True, capture_output=True,
                              env={**os.environ, "ROOT": str(self.root), **env}, timeout=15)

    def install(self, *args, **env):
        return self.run_script("install.sh", *args or (IP,), **env)

    def assert_clean(self):
        self.assertFalse((self.root / "etc/cudy-remote").exists())
        self.assertFalse((self.root / "etc/init.d/cudy-remote").exists())
        self.assertFalse((self.root / "enabled").exists())
        self.assertFalse((self.root / "running").exists())

    def test_luci_rpc_filters_networks_and_credentials(self):
        install = self.install()
        self.assertEqual(install.returncode, 0, install.stderr)
        rpc = self.root / "usr/libexec/rpcd/openwrt-pult"
        def call(*args, data=""):
            proc = subprocess.run(["sh", rpc, *args], input=data, text=True, capture_output=True,
                                  env={**os.environ, "ROOT": str(self.root)}, check=True)
            return json.loads(proc.stdout)
        self.assertIn("set_network", call("list"))
        status = call("call", "info")
        self.assertEqual(status["network"], "lan")
        self.assertTrue(status["token_set"])
        self.assertNotIn("token", status)
        self.assertIn("BEGIN CERTIFICATE", status["certificate"])
        networks = {x["name"]: x for x in call("call", "networks")["networks"]}
        self.assertEqual(set(networks), {"lan", "guest"})
        self.assertEqual(networks["lan"]["ssids"], ["Test-2G"])
        self.assertFalse(call("call", "set_network", data='{"network":"wan"}')["ok"])
        self.assertFalse(call("call", "set_network", data='{"network":"lan; reboot"}')["ok"])
        self.assertTrue(call("call", "set_network", data='{"network":"guest"}')["ok"])
        old = call("call", "reveal")["token"]
        self.assertEqual(call("call", "rotate"), {"ok": True})
        self.assertNotEqual(call("call", "reveal")["token"], old)

    def test_refuses_wan_mismatched_address_and_public_address(self):
        for args in ((IP, "wan", "wan"), ("192.168.2.9", "wan", "lan"), ("8.8.8.8",)):
            with self.subTest(args=args):
                self.assertNotEqual(self.install(*args).returncode, 0)
                self.assert_clean()

    def test_install_failure_rolls_back(self):
        for env in ({"PROBE_FAIL": "1"}, {"RPC_FAIL": "1"}):
            with self.subTest(env=env):
                self.assertNotEqual(self.install(**env).returncode, 0)
                self.assert_clean()
                self.assertFalse(any(Path(str(self.root) + k).exists() for k in TARGETS))

    def test_install_network_change_rotation_and_uninstall(self):
        install = self.install()
        self.assertEqual(install.returncode, 0, install.stderr)
        cfg = self.root / "etc/cudy-remote"
        token = (cfg / "token").read_text()
        self.assertRegex(token.strip(), r"^[0-9a-f]{64}$")
        self.assertNotIn(token.strip(), install.stdout + install.stderr)
        self.assertEqual((cfg / "token").stat().st_mode & 0o777, 0o600)
        self.assertEqual((cfg / "www/cgi-bin/pult").stat().st_mode & 0o777, 0o755)
        self.assertEqual((cfg / "source_subnet").read_text().strip(), IP + "/24")
        self.assertNotEqual(self.install().returncode, 0)  # refuses overwrite
        ctl = self.root / "usr/sbin/openwrt-pultctl"
        self.assertNotEqual(self.run_script(str(ctl), "network", "guest", PROBE_FAIL="1").returncode, 0)
        self.assertEqual((cfg / "ip").read_text().strip(), IP)
        self.assertTrue((self.root / "running").exists())
        self.assertEqual(self.run_script(str(ctl), "network", "guest").returncode, 0)
        self.assertEqual((cfg / "source_subnet").read_text().strip(), "192.168.3.1/28")
        self.assertEqual((cfg / "token").read_text(), token)
        san = subprocess.check_output(["openssl", "x509", "-in", cfg / "server.crt", "-noout", "-ext", "subjectAltName"], text=True)
        self.assertIn("192.168.3.1", san)
        self.assertEqual(self.run_script(str(ctl), "rotate").returncode, 0)
        self.assertNotEqual((cfg / "token").read_text(), token)
        self.assertEqual(self.run_script("uninstall.sh").returncode, 0)
        self.assert_clean()
        self.assertTrue((self.root / "etc/init.d/podkop").exists())


if __name__ == "__main__":
    unittest.main()
