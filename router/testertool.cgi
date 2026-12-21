#!/bin/sh
# Dedicated, TLS-only uhttpd instance. No caller-supplied paths, URLs or commands.
PATH=/usr/sbin:/usr/bin:/sbin:/bin
export PATH
umask 077
cfg=/etc/testertool
init=/etc/init.d/podkop
probe=https://www.gstatic.com/generate_204
IFS= read -r lan_ip < "$cfg/ip"
tab=PodkopTable
reply() { printf 'Status: %s\r\nContent-Type: application/json\r\nCache-Control: no-store\r\n\r\n%s\n' "$1" "$2"; exit; }
fail() { reply "$1" "{\"ok\":false,\"error\":\"$2\"}"; }
ok() { reply '200 OK' "$1"; }
[ -r "$cfg/token" ] || fail '503 Service Unavailable' not_configured
IFS= read -r token < "$cfg/token"
[ "${#token}" -eq 64 ] && [ "${HTTP_AUTHORIZATION:-}" = "Bearer $token" ] || fail '401 Unauthorized' unauthorized
if [ -e "$cfg/source_subnet" ] || [ -L "$cfg/source_subnet" ]; then
  subnet=
  IFS= read -r subnet < "$cfg/source_subnet" || fail '403 Forbidden' source_denied
  awk -v cidr="$subnet" -v src="${REMOTE_ADDR:-}" '
    function ipv4(s, a,i,n) {
      if(split(s,a,"[.]")!=4) return -1
      for(i=1;i<=4;i++) {
        if(a[i]!~/^(0|[1-9][0-9]*)$/||length(a[i])>3||a[i]+0>255) return -1
        n=n*256+a[i]
      }
      return n
    }
    BEGIN {
      if(split(cidr,c,"/")!=2||length(c[2])>2||c[2]!~/^[1-9][0-9]*$/||c[2]+0>32) exit 1
      a=ipv4(c[1]); b=ipv4(src); span=2^(32-c[2])
      exit (a<0||b<0||int(a/span)!=int(b/span))
    }' </dev/null || fail '403 Forbidden' source_denied
fi
wan=wan
[ ! -r "$cfg/wan" ] || IFS= read -r wan < "$cfg/wan"
case "$wan" in ''|*[!a-zA-Z0-9_-]*) fail '503 Service Unavailable' bad_wan_name;; esac
podkop_up() { nft list chain inet "$tab" mangle >/dev/null 2>&1 && nft list chain inet "$tab" proxy >/dev/null 2>&1; }
box_up() { pidof sing-box >/dev/null 2>&1 || pidof podkop-engine >/dev/null 2>&1; }
enabled() { "$init" enabled >/dev/null 2>&1; }
b() { if "$@"; then printf true; else printf false; fi; }
state() { printf '{"ok":true,"podkop":%s,"box":%s,"enabled":%s}' "$(b podkop_up)" "$(b box_up)" "$(b enabled)"; }
# Use the same conffile as the sing-box service (Podkop 0.7.24 writes this path).
clash_config() {
  path=$(uci -q get sing-box.main.conffile 2>/dev/null) || path=
  if [ -z "$path" ]; then path=$(uci -q get podkop.settings.config_path 2>/dev/null) || path=; fi
  if [ -n "$path" ]; then
    case "$path" in /*) :;; *) return 1;; esac
    [ -f "$path" ] && [ -r "$path" ] || return 1
    listener=$(jq -er '.experimental.clash_api.external_controller | strings' "$path" 2>/dev/null) || return 1
    secret=$(jq -er '.experimental.clash_api.secret // "" | strings | select(explode | all(. >= 32 and . != 127))' "$path" 2>/dev/null) || return 1
  else
    # Older installs may not have a managed sing-box conffile in UCI.
    host=$(uci -q get podkop.settings.service_listen_address 2>/dev/null) || host=
    [ -n "$host" ] || host=$lan_ip
    listener="$host:9090"
    secret=$(uci -q get podkop.settings.yacd_secret_key 2>/dev/null) || secret=
  fi
  if [ -e "$cfg/clash-token" ]; then IFS= read -r secret < "$cfg/clash-token" || return 1; fi
  printf '%s' "$secret" | LC_ALL=C grep -q '[[:cntrl:]]' && return 1
  host=${listener%:*}; port=${listener##*:}
  [ "$host" != "$listener" ] || return 1
  case "$host" in ''|0.0.0.0) host=127.0.0.1;; esac
  case "$host" in *[!0-9.]*) return 1;; esac
  case "$port" in ''|*[!0-9]*) return 1;; esac
  awk -v host="$host" -v port="$port" '
    BEGIN {
      if(split(host, a, "[.]")!=4 || port!~/^[1-9][0-9]*$/ || length(port)>5 || port+0>65535) exit 1
      for(i=1;i<=4;i++) if(a[i]!~/^(0|[1-9][0-9]*)$/ || length(a[i])>3 || a[i]+0>255) exit 1
      exit !(a[1]==127 || a[1]==10 || (a[1]==192&&a[2]==168) || (a[1]==172&&a[2]>=16&&a[2]<=31))
    }' </dev/null || return 1
  api="http://$host:$port"
}
remote() {
  # Pass the header on stdin, not via a process argument or a log.
  printf 'Authorization: Bearer %s\n' "$secret" |
    curl -fsS --noproxy '*' --connect-timeout 2 --max-time 6 --max-filesize 393216 \
      -H @- "$api/$1" 2>/dev/null
}
inventory() {
  clash_config || fail '503 Service Unavailable' clash_config_invalid
  wanted=
  if [ -e "$cfg/urltest_group" ]; then
    IFS= read -r wanted < "$cfg/urltest_group" || fail '503 Service Unavailable' clash_config_invalid
    case "$wanted" in ''|*[!a-zA-Z0-9_.-]*) fail '503 Service Unavailable' clash_config_invalid;; esac
    [ "$wanted" != GLOBAL ] && [ "${#wanted}" -le 63 ] || fail '503 Service Unavailable' clash_config_invalid
  fi
  raw=$(remote proxies) || fail '503 Service Unavailable' clash_unavailable
  data=$(printf '%s' "$raw" | jq -ce --arg wanted "$wanted" '
    def group: type=="object" and (.all|type)=="array";
    # OpenWrt jq can be built without the regular expression engine.
    def safe: if type=="string" then
      length>=1 and length<=63 and
      (explode | all(.==45 or .==46 or .==95 or (.>=48 and .<=57) or
                     (.>=65 and .<=90) or (.>=97 and .<=122)))
      else false end;
    .proxies | select(type=="object") as $p |
    if $wanted!="" then $p[$wanted] | if group then . else {error:"clash_group_unavailable"} end
    elif ($p["main-urltest-out"] | group) then $p["main-urltest-out"]
    else [$p | to_entries[] | select(.key!="GLOBAL" and (.value|group)) |
      .value | select((.type // "" | ascii_downcase | split("-") | join("") | split("_") | join(""))=="urltest")] |
      if length==1 then .[0] elif length>1 then {error:"clash_group_ambiguous"}
      else {error:"clash_group_unavailable"} end
    end |
    if has("error") then . else
      {ok:true,active:((.now|select(safe)) // ""),nodes:[.all[]|select(safe)|{name:.,ms:null}][0:32]}
    end' 2>/dev/null) || fail '503 Service Unavailable' clash_response_invalid
  reason=$(printf '%s' "$data" | jq -r '.error // ""')
  case "$reason" in
    clash_group_unavailable|clash_group_ambiguous) fail '503 Service Unavailable' "$reason";;
  esac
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
    inventory
    ok "$data";;
  GET:op=active)
    inventory
    name=$(printf '%s' "$data" | jq -er '.active') ||
      fail '503 Service Unavailable' no_active_node
    case "$name" in ''|*[!a-zA-Z0-9_.-]*) fail '503 Service Unavailable' no_active_node;; esac
    [ "${#name}" -le 63 ] || fail '503 Service Unavailable' no_active_node
    d=$(delay "$name") || d=null
    # Never label a latency as active if URLTest switched while it ran.
    inventory
    [ "$(printf '%s' "$data" | jq -r .active)" = "$name" ] ||
      fail '409 Conflict' active_changed
    ok "$(jq -cn --arg name "$name" --argjson ms "$d" '{ok:true,name:$name,ms:$ms}')";;
  GET:op=delay\&id=*)
    name=${QUERY_STRING#op=delay\&id=}
    case "$name" in ''|*[!a-zA-Z0-9_.-]*) fail '400 Bad Request' bad_node;; esac
    [ "${#name}" -le 63 ] || fail '400 Bad Request' bad_node
    inventory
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
    mkdir /tmp/testertool-action.lock 2>/dev/null || fail '409 Conflict' busy
    trap 'rmdir /tmp/testertool-action.lock 2>/dev/null || :' EXIT
    timeout 18 "$init" "$action" >/dev/null 2>&1 ||
      fail '503 Service Unavailable' command_failed
    case "$action" in
      start|restart) i=0; while [ "$i" -lt 4 ] && ! (podkop_up && box_up); do sleep 1; i=$((i+1)); done;;
    esac
    ok "$(state)";;
  *) fail '404 Not Found' unknown_operation;;
esac

