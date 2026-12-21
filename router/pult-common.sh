#!/bin/sh
# Shared root-only lifecycle helpers; never print credentials.
pult_cfg=/etc/cudy-remote
pult_service=/etc/init.d/cudy-remote
pult_fail(){ printf '%s\n' "$*" >&2; exit 1; }
pult_private_ip(){
  printf '%s\n' "$1" | awk -F. 'NF!=4{exit 1}{for(i=1;i<=4;i++)if($i !~ /^(0|[1-9][0-9]*)$/||length($i)>3||$i>255)exit 1; if(!($1==10||($1==192&&$2==168)||($1==172&&$2>=16&&$2<=31)))exit 1}'
}
pult_name(){
  case "$1" in ''|*[!0-9a-zA-Z_-]*) return 1;; esac
  [ "${#1}" -le 32 ]
}
pult_network(){
  local n="$1" expected="${2:-}" wan="${3:-wan}" state pair
  pult_name "$n" || return 1
  case "$n" in wan|wan6|wwan|loopback) return 1;; esac
  [ "$n" != "$wan" ] || return 1
  [ "$(uci -q get "network.$n.proto")" = static ] || return 1
  state=$(ubus call "network.interface.$n" status 2>/dev/null) || return 1
  pair=$(printf '%s' "$state" | jq -er --arg ip "$expected" '
    select(.up==true) | .["ipv4-address"] | arrays |
    map(select((.address|type)=="string" and (.mask|type)=="number"
               and (.mask>=1 and .mask<=32 and .mask==(.mask|floor))
               and ($ip=="" or .address==$ip))) | first | select(.) |
    "\(.address) \(.mask)"') || return 1
  set -- $pair
  [ "$#" = 2 ] && pult_private_ip "$1" || return 1
  printf '%s %s\n' "$1" "$2"
}
pult_cert(){
  local cfg="$1" ip="$2"
  openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -sha256 -nodes -days 730 \
    -keyout "$cfg/server.key" -out "$cfg/server.crt" -subj "/CN=$ip" \
    -addext "subjectAltName=IP:$ip" -addext "basicConstraints=critical,CA:TRUE" >/dev/null 2>&1
}
pult_probe(){
  local cfg="$1" ip="$2" i=0 token out
  IFS= read -r token < "$cfg/token" || return 1
  while [ "$i" -lt 6 ]; do
    out=$(printf 'header = "Authorization: Bearer %s"\n' "$token" |
      curl --config - -fsS --noproxy '*' --connect-timeout 2 --max-time 3 \
        --cacert "$cfg/server.crt" "https://$ip:8443/cgi-bin/pult?op=status" 2>/dev/null) &&
      printf '%s' "$out" | jq -e '.ok==true' >/dev/null && return 0
    i=$((i+1)); sleep 1
  done
  return 1
}
pult_restart_rpc(){
  if [ -x /etc/init.d/rpcd ]; then /etc/init.d/rpcd restart || return 1; fi
  rm -f /tmp/luci-indexcache /tmp/luci-indexcache.* 2>/dev/null || :
}
pult_wifi_id(){
  printf '%s\n' "$1" | grep -Eq '^([A-Za-z0-9_-]{1,32}|@wifi-iface\[[0-9]{1,4}\])$'
}
pult_wifi_segment(){
  local id="$1" net="$2" radio band networks
  pult_wifi_id "$id" && pult_name "$net" || return 1
  [ "$(uci -q get "wireless.$id")" = wifi-iface ] || return 1
  [ "$(uci -q get "wireless.$id.mode")" = ap ] || return 1
  [ "$(uci -q get "wireless.$id.disabled")" != 1 ] || return 1
  radio=$(uci -q get "wireless.$id.device") || return 1
  pult_name "$radio" || return 1
  [ "$(uci -q get "wireless.$radio.disabled")" != 1 ] || return 1
  band=$(uci -q get "wireless.$radio.band")
  [ -n "$band" ] || band=$(uci -q get "wireless.$radio.hwmode")
  case "$band" in 2g|11g) :;; *) return 1;; esac
  networks=$(uci -q get "wireless.$id.network") || return 1
  case " $networks " in *" $net "*) :;; *) return 1;; esac
}
pult_wifi_ssid(){
  local ssid
  ssid=$(uci -q get "wireless.$1.ssid") || return 1
  [ -n "$ssid" ] && [ "${#ssid}" -le 32 ] || return 1
  printf '%s' "$ssid" | jq -eRs 'explode | all(.>=32 and .!=127)' >/dev/null || return 1
  printf '%s\n' "$ssid"
}
pult_wifi_ids(){
  local id
  uci -q show wireless | sed -n 's/^wireless\.\([^.=]*\)=wifi-iface$/\1/p' |
    while IFS= read -r id; do
      if pult_wifi_segment "$id" "$1" && pult_wifi_ssid "$id" >/dev/null; then
        printf '%s\n' "$id"
      fi
    done
}
pult_current_wifi() (
  set -f
  local id= expected= actual net="$1"
  if [ -f "$pult_cfg/wifi_profile" ]; then
    { IFS= read -r id; IFS= read -r expected; } < "$pult_cfg/wifi_profile" || return 1
    [ -n "$id" ] || return 1
    pult_wifi_segment "$id" "$net" || return 1
    actual=$(pult_wifi_ssid "$id") && [ "$actual" = "$expected" ] || return 1
  else
    set -- $(pult_wifi_ids "$net")
    [ "$#" = 1 ] || return 1
    id="$1"
  fi
  printf '%s\n' "$id"
)
pult_wifi_password(){
  local net id encryption key
  IFS= read -r net < "$pult_cfg/network" || return 1
  id=$(pult_current_wifi "$net") || return 1
  encryption=$(uci -q get "wireless.$id.encryption") || return 1
  case "$encryption" in
    none) return 0;;
    psk*|sae*) :;;
    *) return 1;;
  esac
  key=$(uci -q get "wireless.$id.key") || return 1
  [ "${#key}" -ge 8 ] && [ "${#key}" -le 63 ] || return 1
  printf '%s' "$key" | jq -eRs 'explode | all(.>=32 and .!=127)' >/dev/null || return 1
  printf '%s' "$key"
}
pult_api_key(){
  local key
  IFS= read -r key < "$pult_cfg/token" || return 1
  [ "${#key}" = 64 ] && printf '%s\n' "$key" | grep -qEx '[a-f0-9]{64}' || return 1
  printf '%s' "$key"
}
