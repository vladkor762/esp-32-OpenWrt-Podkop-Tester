#!/bin/sh
# Install only TesterTool; do not make changes to Podkop, wireless, network or firewall.
set -eu
PATH=/usr/sbin:/usr/bin:/sbin:/bin
export PATH
umask 077
cd "$(dirname "$0")"
. ./testertool-common.sh
[ "$(id -u)" = 0 ] || tt_fail 'Run as root over your trusted LAN.'
ip=${1:?Usage: sh install.sh ROUTER_IPV4 [wan-network] [lan-network]}
wan=${2:-wan}; net=${3:-lan}
tt_private_ip "$ip" && tt_name "$wan" && tt_name "$net" || tt_fail 'Invalid LAN IPv4 or logical network.'
[ -x /etc/init.d/podkop ] || tt_fail 'Podkop service not found. Install/configure Podkop first.'
[ -d /usr/share/luci/menu.d ] && [ -x /etc/init.d/rpcd ] || tt_fail 'LuCI and rpcd are required.'
for tool in uhttpd ubus uci ucode nft ping ip; do
  command -v "$tool" >/dev/null || tt_fail "OpenWrt prerequisite missing: $tool."
done
need=
command -v openssl >/dev/null || need="$need openssl-util"
command -v timeout >/dev/null || need="$need coreutils-timeout"
command -v jq >/dev/null || need="$need jq"
command -v curl >/dev/null || need="$need curl"
if [ -n "$need" ]; then
  command -v apk >/dev/null || tt_fail "apk is required to install missing packages:$need."
  printf 'Installing missing packages:%s\n' "$need"
  apk update && apk add $need || tt_fail 'Dependency installation failed.'
fi
for tool in openssl timeout jq curl; do
  command -v "$tool" >/dev/null || tt_fail "Dependency not installed: $tool."
done
pair=$(tt_network "$net" "$ip" "$wan") || tt_fail 'The requested IP must belong to the selected active, static private LAN interface.'
set -- $pair; prefix="$2"
files='/usr/libexec/rpcd/testertool
/usr/share/luci/menu.d/luci-app-testertool.json
/usr/share/rpcd/acl.d/luci-app-testertool.json
/usr/share/ucode/luci/testertool_secrets.uc
/www/luci-static/resources/view/testertool/settings.js'
for f in testertool.cgi testertool.init testertool-common.sh testertoolctl; do
  [ -f "$f" ] || tt_fail "Incomplete archive: $f."
done
for f in $files; do
  [ -f "luci-root$f" ] || tt_fail "Incomplete archive: luci-root$f."
done
mkdir /var/lock/testertool.lock 2>/dev/null || tt_fail 'TesterTool setup is busy.'
tmp= writing=0 success=0
cleanup(){
  rc=$?
  trap - EXIT
  if [ "$writing" = 1 ] && [ "$success" != 1 ]; then
    if [ -x "$tt_service" ]; then
      "$tt_service" stop >/dev/null 2>&1 || :
      "$tt_service" disable >/dev/null 2>&1 || :
    fi
    rm -f "$tt_service" /usr/libexec/testertool-common.sh /usr/sbin/testertoolctl $files
    rm -rf "$tt_cfg"
    tt_restart_rpc >/dev/null 2>&1 || :
  fi
  [ -z "$tmp" ] || rm -rf "$tmp"
  rmdir /var/lock/testertool.lock 2>/dev/null || :
  exit "$rc"
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM
for f in "$tt_cfg" "$tt_service" /usr/libexec/testertool-common.sh /usr/sbin/testertoolctl $files; do
  [ ! -e "$f" ] && [ ! -L "$f" ] || tt_fail "Already installed: $f. Remove only TesterTool before a clean installation."
done
tmp=$(mktemp -d /etc/.testertool-install.XXXXXX)
mkdir -p "$tmp/config/www/cgi-bin"
printf '%s\n' "$ip" > "$tmp/config/ip"
printf '%s/%s\n' "$ip" "$prefix" > "$tmp/config/source_subnet"
printf '%s\n' "$wan" > "$tmp/config/wan"
printf '%s\n' "$net" > "$tmp/config/network"
openssl rand -hex 32 > "$tmp/config/token"
tt_cert "$tmp/config" "$ip" || tt_fail 'Could not generate the HTTPS certificate.'
cp testertool.cgi "$tmp/config/www/cgi-bin/testertool"
# uhttpd checks the executable bit for other users. The config parent is root-only.
chmod 0755 "$tmp/config/www/cgi-bin/testertool"
writing=1
mv "$tmp/config" "$tt_cfg"
mkdir -p /usr/libexec/rpcd /usr/share/rpcd/acl.d /usr/share/ucode/luci /www/luci-static/resources/view/testertool
cp testertool.init "$tt_service"
cp testertool-common.sh /usr/libexec/testertool-common.sh
cp testertoolctl /usr/sbin/testertoolctl
chmod 0755 "$tt_service" /usr/sbin/testertoolctl
chmod 0644 /usr/libexec/testertool-common.sh
"$tt_service" start
tt_probe "$tt_cfg" "$ip" || tt_fail 'HTTPS check failed; the unfinished installation will be removed.'
for f in $files; do
  cp "luci-root$f" "$f"
  case "$f" in /usr/libexec/rpcd/*) chmod 0755 "$f";; *) chmod 0644 "$f";; esac
done
# Exercise the actual LuCI function-action calling convention without reading credentials.
ucode -e '
  const handler = require("luci.testertool_secrets");
  let status;
  const http = {
    getenv: k => ({ HTTPS: "on", REQUEST_METHOD: "POST" })[k],
    getcookie: k => (k == "sysauth_https") ? "test-session" : null,
    formvalue: k => (k == "token") ? "test-token" : "test-invalid-field",
    status: n => { status = n; },
    header: () => {},
    prepare_content: () => {}
  };
  const ctx = {
    authuser: "root", authsession: "test-session", authtoken: "test-token",
    authacl: { "access-group": { "luci-app-testertool": ["read", "write"] } }
  };
  const body = render(() => call(handler.reveal, handler, proto({ http, ctx }, global)));
  assert(status == 400 && json(body).error == "invalid_field");
' || tt_fail 'Could not run the native LuCI module; the unfinished installation will be removed.'
"$tt_service" enable
tt_restart_rpc || tt_fail 'Could not reload rpcd.'
success=1
printf '\nTesterTool installed. LuCI → Services → TesterTool.\nAPI: https://%s:8443/cgi-bin/testertool\n' "$ip"
