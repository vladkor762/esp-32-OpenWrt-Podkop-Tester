#!/bin/sh
# Native ucode integration: run the LuCI function-action calling convention.
# Credential fixtures live in a temporary directory, never in the router paths.
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
tmp=$(mktemp -d /tmp/testertool-dispatch.XXXXXXXX)
trap 'rm -rf "$tmp"' EXIT
mkdir "$tmp/luci"
printf '%064d\n' 0 > "$tmp/token"
printf '%s\n' '#!/bin/sh' 'printf "%s" "fake wifi & fixture"' > "$tmp/wifi"
chmod 0700 "$tmp/wifi"
sed -e "s|/etc/testertool/token|$tmp/token|" \
    -e "s|/usr/sbin/testertoolctl secret-wifi|$tmp/wifi|" \
    "$root/router/luci-root/usr/share/ucode/luci/testertool_secrets.uc" > "$tmp/luci/testertool_secrets.uc"
TESTERTOOL_FIXTURE="$tmp" "${UCODE_BIN:-ucode}" -L "$tmp" -e '
const mod = require("luci.testertool_secrets");
function request(opts) {
  const request = {
    HTTPS: opts.https ?? "on",
    REQUEST_METHOD: opts.method ?? "POST",
    QUERY_STRING: opts.query ?? "",
    HTTP_X_FORWARDED_PROTO: "https"
  };
  let code, headers = {}, wire;
  const http = {
    getenv: k => request[k],
    getcookie: k => (k == "sysauth_https" && !opts.no_cookie) ? "sid" : null,
    formvalue: k => k == "token" ? (opts.csrf ?? "form-token") : opts.field,
    status: n => { code = n; },
    header: (k, v) => { headers[k] = v; },
    prepare_content: v => { headers["Content-Type"] = v; },
    write_headers: () => { assert(code, "Missing status"); },
    output: v => { wire = v; }
  };
  const ctx = {
    authuser: opts.user ?? "root",
    authsession: "sid",
    authtoken: "form-token",
    authacl: { "access-group": { "luci-app-testertool": opts.grant ?? ["read", "write"] } }
  };
  const env = proto({ http, ctx }, global);
  const rendered = render(() => {
    call(mod.reveal, mod, env, "unexpected-path-arg");
  });
  http.write_headers();
  http.output(rendered);
  assert(headers["Cache-Control"] == "no-store");
  assert(headers["Content-Type"] == "application/json");
  return { code, body: json(wire) };
}
for (let pair in [
  [{https: "off"}, "https_required"],
  [{method: "GET"}, "wrong_request"],
  [{query: "field=x"}, "wrong_request"],
  [{user: "guest"}, "root_required"],
  [{no_cookie: true}, "https_session_required"],
  [{grant: ["read"]}, "write_acl_required"],
  [{csrf: "wrong"}, "csrf_required"]
]) {
  const res = request({ ...pair[0], field: "api_key" });
  assert(res.code == 403 && !res.body.ok && res.body.error == pair[1] && res.body.value == null);
}
const key = request({field: "api_key"});
assert(key.code == 200 && key.body.ok && key.body.value == sprintf("%064d", 0));
const wifi = request({field: "wifi_password"});
assert(wifi.code == 200 && wifi.body.ok && wifi.body.value == "fake wifi & fixture");
const invalid = request({field: ["api_key", "wifi_password"]});
assert(invalid.code == 400 && !invalid.body.ok && invalid.body.value == null);
const fs = require("fs");
const fixture = getenv("TESTERTOOL_FIXTURE");
assert(fs.writefile(fixture + "/token", "not-a-key"));
assert(fs.writefile(fixture + "/wifi", "#!/bin/sh\nprintf leaked-test-fixture\nexit 1\n"));
for (let field in ["api_key", "wifi_password"]) {
  const absent = request({field});
  assert(absent.code == 404 && absent.body.error == "unavailable" && absent.body.value == null);
}
'
printf '%s\n' 'Native ucode: LuCI dispatch, both fields, headers and authorization checks passed.'
