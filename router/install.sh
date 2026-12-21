#!/bin/sh
# Install only TesterTool; do not make changes to Podkop, wireless, network or firewall.
set -eu
PATH=/usr/sbin:/usr/bin:/sbin:/bin
export PATH
umask 077
cd "$(dirname "$0")"
. ./pult-common.sh
[ "$(id -u)" = 0 ] || pult_fail 'Run as root over your trusted LAN.'
ip=${1:?Usage: sh install.sh ROUTER_IPV4 [wan-network] [lan-network]}
wan=${2:-wan}; net=${3:-lan}
pult_private_ip "$ip" && pult_name "$wan" && pult_name "$net" || pult_fail 'Invalid LAN IPv4 or logical network.'
[ -x /etc/init.d/podkop ] || pult_fail 'Podkop service not found. Install/configure Podkop first.'
[ -d /usr/share/luci/menu.d ] && [ -x /etc/init.d/rpcd ] || pult_fail 'LuCI and rpcd are required.'
for tool in uhttpd ubus uci nft ping ip; do
  command -v "$tool" >/dev/null || pult_fail "OpenWrt prerequisite missing: $tool."
done
need=
command -v openssl >/dev/null || need="$need openssl-util"
command -v timeout >/dev/null || need="$need coreutils-timeout"
command -v jq >/dev/null || need="$need jq"
command -v curl >/dev/null || need="$need curl"
if [ -n "$need" ]; then
  command -v apk >/dev/null || pult_fail "apk is required to install missing packages:$need."
  printf 'Installing missing packages:%s\n' "$need"
  apk update && apk add $need || pult_fail 'Dependency installation failed.'
fi
for tool in openssl timeout jq curl; do
  command -v "$tool" >/dev/null || pult_fail "Dependency not installed: $tool."
done
pair=$(pult_network "$net" "$ip" "$wan") || pult_fail 'The requested IP must belong to the selected active, static private LAN interface.'
set -- $pair; prefix="$2"
files='/usr/libexec/rpcd/openwrt-pult
/usr/share/luci/menu.d/luci-app-openwrt-pult.json
/usr/share/rpcd/acl.d/luci-app-openwrt-pult.json
/usr/share/ucode/luci/testertool_secrets.uc
/www/luci-static/resources/view/openwrt-pult/settings.js'
for f in cudy-api.cgi cudy-remote.init pult-common.sh openwrt-pultctl; do
  [ -f "$f" ] || pult_fail "Incomplete archive: $f."
done
for f in $files; do
  [ -f "luci-root$f" ] || pult_fail "Incomplete archive: luci-root$f."
done
mkdir /var/lock/openwrt-pult.lock 2>/dev/null || pult_fail 'TesterTool setup is busy.'
tmp= writing=0 success=0
cleanup(){
  rc=$?
  trap - EXIT
  if [ "$writing" = 1 ] && [ "$success" != 1 ]; then
    if [ -x "$pult_service" ]; then
      "$pult_service" stop >/dev/null 2>&1 || :
      "$pult_service" disable >/dev/null 2>&1 || :
    fi
    rm -f "$pult_service" /usr/libexec/openwrt-pult-common.sh /usr/sbin/openwrt-pultctl $files
    rm -rf "$pult_cfg"
    pult_restart_rpc >/dev/null 2>&1 || :
  fi
  [ -z "$tmp" ] || rm -rf "$tmp"
  rmdir /var/lock/openwrt-pult.lock 2>/dev/null || :
  exit "$rc"
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM
for f in "$pult_cfg" "$pult_service" /usr/libexec/openwrt-pult-common.sh /usr/sbin/openwrt-pultctl $files; do
  [ ! -e "$f" ] && [ ! -L "$f" ] || pult_fail "Already installed: $f. Remove only TesterTool before a clean installation."
done
tmp=$(mktemp -d /etc/.openwrt-pult-install.XXXXXX)
mkdir -p "$tmp/config/www/cgi-bin"
printf '%s\n' "$ip" > "$tmp/config/ip"
printf '%s/%s\n' "$ip" "$prefix" > "$tmp/config/source_subnet"
printf '%s\n' "$wan" > "$tmp/config/wan"
printf '%s\n' "$net" > "$tmp/config/network"
openssl rand -hex 32 > "$tmp/config/token"
pult_cert "$tmp/config" "$ip" || pult_fail 'Could not generate the HTTPS certificate.'
cp cudy-api.cgi "$tmp/config/www/cgi-bin/pult"
# uhttpd checks the executable bit for other users. The config parent is root-only.
chmod 0755 "$tmp/config/www/cgi-bin/pult"
writing=1
mv "$tmp/config" "$pult_cfg"
mkdir -p /usr/libexec/rpcd /usr/share/rpcd/acl.d /usr/share/ucode/luci /www/luci-static/resources/view/openwrt-pult
cp cudy-remote.init "$pult_service"
cp pult-common.sh /usr/libexec/openwrt-pult-common.sh
cp openwrt-pultctl /usr/sbin/openwrt-pultctl
chmod 0755 "$pult_service" /usr/sbin/openwrt-pultctl
chmod 0644 /usr/libexec/openwrt-pult-common.sh
"$pult_service" start
pult_probe "$pult_cfg" "$ip" || pult_fail 'HTTPS check failed; the unfinished installation will be removed.'
for f in $files; do
  cp "luci-root$f" "$f"
  case "$f" in /usr/libexec/rpcd/*) chmod 0755 "$f";; *) chmod 0644 "$f";; esac
done
"$pult_service" enable
pult_restart_rpc || pult_fail 'Could not reload rpcd.'
success=1
printf '\nTesterTool installed. LuCI → Services → TesterTool.\nAPI: https://%s:8443/cgi-bin/pult\n' "$ip"
