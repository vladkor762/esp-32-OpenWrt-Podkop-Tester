#!/bin/sh
# Removes only TesterTool files; no third-party packages or router settings.
set -eu
PATH=/usr/sbin:/usr/bin:/sbin:/bin
export PATH
[ "$(id -u)" = 0 ] || { echo 'Run as root.' >&2; exit 1; }
mkdir /var/lock/openwrt-pult.lock 2>/dev/null || { echo 'TesterTool setup is busy.' >&2; exit 1; }
trap 'rmdir /var/lock/openwrt-pult.lock 2>/dev/null || :' EXIT
trap 'exit 1' HUP INT TERM
if [ -x /etc/init.d/cudy-remote ]; then
  /etc/init.d/cudy-remote stop
  /etc/init.d/cudy-remote disable
fi
rm -f /etc/init.d/cudy-remote /usr/libexec/openwrt-pult-common.sh /usr/sbin/openwrt-pultctl \
  /usr/libexec/rpcd/openwrt-pult /usr/share/luci/menu.d/luci-app-openwrt-pult.json \
  /usr/share/rpcd/acl.d/luci-app-openwrt-pult.json /usr/share/ucode/luci/testertool_secrets.uc /www/luci-static/resources/view/openwrt-pult/settings.js
rm -rf /etc/cudy-remote
rm -f /tmp/luci-indexcache /tmp/luci-indexcache.*
if [ -x /etc/init.d/rpcd ]; then /etc/init.d/rpcd restart; fi
echo 'TesterTool removed.'
