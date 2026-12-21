#!/bin/sh
# Run only over your trusted LAN SSH session; does not change WAN/firewall/Podkop.
set -eu
[ "$(id -u)" = 0 ] || { echo 'Run as root over SSH'; exit 1; }
cd "$(dirname "$0")"
LAN_IP=${1:?Usage: sh install.sh ROUTER_LAN_IP [wan-interface]}
WAN_IF=${2:-wan}
printf '%s\n' "$LAN_IP" | awk -F. 'NF!=4{exit 1}{for(i=1;i<=4;i++)if($i !~ /^[0-9]+$/ || $i>255)exit 1; if(!($1==10||($1==192&&$2==168)||($1==172&&$2>=16&&$2<=31)))exit 1}'
case "$WAN_IF" in ''|*[!0-9a-zA-Z_-]*) echo Invalid WAN interface; exit 1;; esac
ip -4 addr show | grep -F "inet $LAN_IP/" >/dev/null || { echo 'IP not assigned to router'; exit 1; }
for x in openssl uhttpd ubus jq curl nft timeout ping ip; do command -v "$x" >/dev/null || { echo "Missing command: $x"; exit 1; }; done
[ -x /etc/init.d/podkop ] || { echo 'Podkop service not found'; exit 1; }
[ ! -e /etc/cudy-remote ] && [ ! -e /etc/init.d/cudy-remote ] || { echo 'Already installed; will not overwrite'; exit 1; }
umask 077
mkdir -p /etc/cudy-remote/www/cgi-bin
cfg=/etc/cudy-remote
printf '%s\n' "$LAN_IP" > "$cfg/ip"
printf '%s\n' "$WAN_IF" > "$cfg/wan"
openssl rand -hex 32 > "$cfg/token"
openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -sha256 -nodes -days 730 \
  -keyout "$cfg/server.key" -out "$cfg/server.crt" -subj "/CN=$LAN_IP" \
  -addext "subjectAltName=IP:$LAN_IP" -addext "basicConstraints=critical,CA:TRUE"
cp cudy-api.cgi "$cfg/www/cgi-bin/pult"
# uhttpd requires S_IXOTH on CGI executables. The config directory stays 0700.
chmod 755 "$cfg/www/cgi-bin/pult"
cat > /etc/init.d/cudy-remote <<'SERVICE'
#!/bin/sh /etc/rc.common
START=95
USE_PROCD=1
start_service() {
    local w ip
    w=/etc/cudy-remote
    IFS= read -r ip < "$w/ip"
    procd_open_instance
    procd_set_param command /usr/sbin/uhttpd -f -s "$ip:8443" -C "$w/server.crt" -K "$w/server.key" -h "$w/www" -x /cgi-bin -n 4 -t 25 -T 8
    procd_set_param respawn 3600 3 5
    procd_close_instance
}
SERVICE
chmod 700 /etc/init.d/cudy-remote
/etc/init.d/cudy-remote start
i=0
while [ "$i" -lt 4 ]; do
  out=$(curl -fsS --noproxy '*' --connect-timeout 2 --max-time 3 --cacert "$cfg/server.crt" \
    -H "Authorization: Bearer $(cat "$cfg/token")" "https://$LAN_IP:8443/cgi-bin/pult?op=status") && break
  i=$((i+1)); sleep 1
done
printf '%s' "${out:-}" | jq -e '.ok==true' >/dev/null ||
  { /etc/init.d/cudy-remote stop; echo 'HTTPS self-test failed; did not enable auto-start'; exit 1; }
/etc/init.d/cudy-remote enable
printf '\nURL: https://%s:8443/cgi-bin/pult\nToken and certificate (keep token private):\n' "$LAN_IP"
cat "$cfg/token" "$cfg/server.crt"
