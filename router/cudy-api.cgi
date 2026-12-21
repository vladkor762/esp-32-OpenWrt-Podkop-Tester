#!/bin/sh
# Dedicated, TLS-only uhttpd instance. No caller-supplied paths, URLs or commands.
PATH=/usr/sbin:/usr/bin:/sbin:/bin
export PATH
umask 077
cfg=/etc/cudy-remote
init=/etc/init.d/podkop
probe=https://www.gstatic.com/generate_204
IFS= read -r lan_ip < "$cfg/ip"
clash_ip=$(uci -q get podkop.settings.service_listen_address 2>/dev/null) || clash_ip=
case "$clash_ip" in ''|*[!0-9.]*) clash_ip=$lan_ip;; esac
api="http://$clash_ip:9090"
tab=PodkopTable
reply() { printf 'Status: %s\r\nContent-Type: application/json\r\nCache-Control: no-store\r\n\r\n%s\n' "$1" "$2"; exit; }
fail() { reply "$1" "{\"ok\":false,\"error\":\"$2\"}"; }
ok() { reply '200 OK' "$1"; }
[ -r "$cfg/token" ] || fail '503 Service Unavailable' not_configured
IFS= read -r token < "$cfg/token"
[ "${#token}" -eq 64 ] && [ "${HTTP_AUTHORIZATION:-}" = "Bearer $token" ] || fail '401 Unauthorized' unauthorized
wan=wan
[ ! -r "$cfg/wan" ] || IFS= read -r wan < "$cfg/wan"
case "$wan" in ''|*[!a-zA-Z0-9_-]*) fail '503 Service Unavailable' bad_wan_name;; esac
podkop_up() { nft list chain inet "$tab" mangle >/dev/null 2>&1 && nft list chain inet "$tab" proxy >/dev/null 2>&1; }
box_up() { pidof sing-box >/dev/null 2>&1 || pidof podkop-engine >/dev/null 2>&1; }
enabled() { "$init" enabled >/dev/null 2>&1; }
b() { if "$@"; then printf true; else printf false; fi; }
state() { printf '{"ok":true,"podkop":%s,"box":%s,"enabled":%s}' "$(b podkop_up)" "$(b box_up)" "$(b enabled)"; }
remote() {
  secret=$(uci -q get podkop.settings.yacd_secret_key 2>/dev/null) || secret=
  [ ! -r "$cfg/clash-token" ] || IFS= read -r secret < "$cfg/clash-token"
  curl -fsS --noproxy '*' --connect-timeout 2 --max-time 6 --max-filesize 393216 \
    -H "Authorization: Bearer $secret" "$api/$1" 2>/dev/null
}
inventory() {
  remote proxies | jq -ce '
    .proxies as $p | $p["main-urltest-out"] as $g
    | if ($g.all|type)!="array" or ($g.now|type)!="string" then error("missing group") else
      {ok:true,active:$g.now, nodes:[$g.all[0:32][] |
       select(type=="string" and test("^[A-Za-z0-9_.-]{1,63}$")) |
       . as $n | {name:$n, ms:null}]} end'
}
delay() {
  enc=$(printf %s "$probe" | jq -sRr @uri)
  ans=$(remote "proxies/$1/delay?timeout=3500&url=$enc") || return 1
  printf '%s' "$ans" | jq -ce '.delay | select(type=="number" and .>0 and .<=10000)'
}
case "${REQUEST_METHOD:-}:${QUERY_STRING:-}" in
  GET:op=status) ok "$(state)";;
  GET:op=wan)
    w=$(ubus call "network.interface.$wan" status 2>/dev/null) || fail '503 Service Unavailable' wan_unknown
    dev=$(printf '%s' "$w" | jq -er 'select(.up==true) | .l3_device | strings') ||
      ok '{"ok":true,"up":false}'
    case "$dev" in ''|*[!a-zA-Z0-9_.:-]*) fail '503 Service Unavailable' wan_unknown;; esac
    # In Podkop 0.7.24, outbound nft marking and TPROXY match TCP/UDP only.
    # Bound ICMP to the WAN L3 device avoids Podkop and does not rely on DNS.
    for addr in 1.1.1.1 8.8.8.8; do
      if ip -4 route get "$addr" oif "$dev" 2>/dev/null | grep -qw "$dev" &&
         ping -I "$dev" -c 1 -W 2 "$addr" >/dev/null 2>&1; then
        ok '{"ok":true,"up":true}'
      fi
    done
    ok '{"ok":true,"up":false}'
    ;;
  GET:op=nodes)
    data=$(inventory) || fail '503 Service Unavailable' clash_unavailable
    ok "$data";;
  GET:op=active)
    data=$(inventory) || fail '503 Service Unavailable' clash_unavailable
    name=$(printf '%s' "$data" | jq -er '.active|select(test("^[A-Za-z0-9_.-]{1,63}$"))') ||
      fail '503 Service Unavailable' no_active_node
    d=$(delay "$name") || d=null
    # Never label a latency as active if URLTest switched while it ran.
    after=$(inventory) || fail '503 Service Unavailable' clash_unavailable
    [ "$(printf '%s' "$after" | jq -r .active)" = "$name" ] ||
      fail '409 Conflict' active_changed
    ok "$(jq -cn --arg name "$name" --argjson ms "$d" '{ok:true,name:$name,ms:$ms}')";;
  GET:op=delay\&id=*)
    name=${QUERY_STRING#op=delay\&id=}
    case "$name" in ''|*[!a-zA-Z0-9_.-]*) fail '400 Bad Request' bad_node;; esac
    [ "${#name}" -le 63 ] || fail '400 Bad Request' bad_node
    data=$(inventory) || fail '503 Service Unavailable' clash_unavailable
    printf '%s' "$data" | jq -e --arg n "$name" 'any(.nodes[]; .name==$n)' >/dev/null ||
      fail '404 Not Found' unknown_node
    d=$(delay "$name") || d=null
    ok "$(jq -cn --argjson ms "$d" '{ok:true,ms:$ms}')";;
  GET:op=routerlog|GET:op=proxylog)
    # Summaries only: never copy subscription URLs, usernames, or raw logs.
    if [ "$QUERY_STRING" = op=proxylog ]; then pat='podkop|sing-box|podkop-engine'; else pat='netifd|procd|firewall|daemon.*wan'; fi
    entries=$(logread 2>/dev/null | grep -Ei "$pat" | tail -n 16 |
      awk '{s=tolower($0); t=$4; if(s~/error|fail|fatal|[.]err[[:space:]]/) l="ERROR"; else if(s~/warn|timeout/) l="WARN"; else if(s~/start|running| link is up/) l="UP"; else if(s~/stop|down/) l="DOWN"; else next;
      if(s~/sing-box|podkop-engine/) m="sing-box"; else if(s~/podkop/) m="Podkop"; else if(s~/netifd/) m="Network"; else if(s~/firewall/) m="Firewall"; else m="System";
      if(t !~ /^[0-9:]+$/) t="--:--"; print t " " m " " l}' | jq -Rn '[inputs]')
    ok "$(jq -cn --argjson lines "${entries:-[]}" '{ok:true,lines:$lines}')";;
  POST:op=start|POST:op=stop|POST:op=restart|POST:op=enable|POST:op=disable)
    action=${QUERY_STRING#op=}
    mkdir /tmp/cudy-remote.lock 2>/dev/null || fail '409 Conflict' busy
    trap 'rmdir /tmp/cudy-remote.lock 2>/dev/null || :' EXIT
    timeout 18 "$init" "$action" >/dev/null 2>&1 ||
      fail '503 Service Unavailable' command_failed
    case "$action" in
      start|restart) i=0; while [ "$i" -lt 4 ] && ! (podkop_up && box_up); do sleep 1; i=$((i+1)); done;;
    esac
    ok "$(state)";;
  *) fail '404 Not Found' unknown_operation;;
esac
