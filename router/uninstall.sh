#!/bin/sh
# Removes only TesterTool files; no third-party packages or router settings.
set -eu
PATH=/usr/sbin:/usr/bin:/sbin:/bin
export PATH
[ "$(id -u)" = 0 ] || { echo 'Run as root.' >&2; exit 1; }
mkdir /var/lock/testertool.lock 2>/dev/null || { echo 'TesterTool setup is busy.' >&2; exit 1; }
trap 'rmdir /var/lock/testertool.lock 2>/dev/null || :' EXIT
trap 'exit 1' HUP INT TERM
if [ -x /etc/init.d/testertool ]; then
  /etc/init.d/testertool stop
  /etc/init.d/testertool disable
fi
rm -f /etc/init.d/testertool /usr/libexec/testertool-common.sh /usr/sbin/testertoolctl \
  /usr/libexec/rpcd/testertool /usr/share/luci/menu.d/luci-app-testertool.json \
  /usr/share/rpcd/acl.d/luci-app-testertool.json /usr/share/ucode/luci/testertool_secrets.uc /www/luci-static/resources/view/testertool/settings.js
rm -rf /etc/testertool
rm -f /tmp/luci-indexcache /tmp/luci-indexcache.*
if [ -x /etc/init.d/rpcd ]; then /etc/init.d/rpcd restart; fi
echo 'TesterTool removed.'
