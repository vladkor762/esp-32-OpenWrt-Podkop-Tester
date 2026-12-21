/* Host policy checks for the LuCI Ucode handler, using mocked dispatcher context. */
'use strict';
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');

const root = path.join(__dirname, '../router/luci-root');
const source = fs.readFileSync(path.join(root, 'usr/share/ucode/luci/testertool_secrets.uc'), 'utf8');
const menu = JSON.parse(fs.readFileSync(path.join(root, 'usr/share/luci/menu.d/luci-app-testertool.json'), 'utf8'));
const acl = JSON.parse(fs.readFileSync(path.join(root, 'usr/share/rpcd/acl.d/luci-app-testertool.json'), 'utf8'));
const route = menu['admin/services/TesterTool/secrets'];
assert.deepEqual(route.auth.methods, ['cookie:sysauth_https']);
assert.equal(route.action.post, true);
assert.equal(route.action.type, 'function');
assert.equal(route.action.module, 'luci.testertool_secrets');
assert.equal(route.action.function, 'reveal');
assert(!/^export\b/m.test(source), 'LuCI require() loads a script, not a static import module');
assert(!acl['luci-app-testertool'].write.ubus['testertool'].includes('reveal'));

// Ucode's `in` checks array membership; JavaScript's checks array property names.
const executable = source.replace(/^import .*\n/m, '')
  .replace("'write' in grant", "grant.includes('write')");
const fixtureKey = 'a'.repeat(64);
const fixtureWifi = 'fake-wifi-secret';
let reads = 0;
let http, ctx, print;
const evaluate = new Function('readfile','popen','trim','type','match','length','sprintf','scope',
  'const http = new Proxy({}, {get: (_, k) => scope.http()[k]});' +
  'const ctx = new Proxy({}, {get: (_, k) => scope.ctx()[k]});' +
  'const print = v => scope.print(v);' + executable);
const { reveal } = evaluate(
  file => { reads++; assert.equal(file, '/etc/testertool/token'); return fixtureKey + '\n'; },
  cmd => { reads++; assert.equal(cmd, '/usr/sbin/testertoolctl secret-wifi'); return {read:() => fixtureWifi, close:() => 0}; },
  x => x.trim(), x => typeof x, (x, p) => x.match(p), x => x.length, (_, x) => JSON.stringify(x),
  { http: () => http, ctx: () => ctx, print: value => print(value) }
);
function request({https='on',method='POST',query='',cookie='session',user='root',write=true,csrf='csrf',field='api_key'} = {}) {
  const local = {HTTPS:https,REQUEST_METHOD:method,QUERY_STRING:query,HTTP_X_FORWARDED_PROTO:'https'};
  let status, body;
  const headers = {};
  http = {
    getenv: k => local[k], getcookie: k => {assert.equal(k,'sysauth_https'); return cookie;},
    formvalue: k => k === 'field' ? field : csrf,
    status: value => {status = value;}, header: (k,v) => {headers[k]=v;},
    prepare_content: v => {headers['Content-Type']=v;}
  };
  ctx = {authuser:user,authsession:'session',authtoken:'csrf',
    authacl:{'access-group':{'luci-app-testertool':write?['read','write']:['read']}}};
  print = value => {body = JSON.parse(value);};
  reveal();
  return {status,body,headers};
}
for (const opts of [{https:'off'},{method:'GET'},{query:'token=csrf'},{cookie:null},{cookie:'http-only-session'}, {user:'guest'},{write:false},{csrf:''}]) {
  const result = request(opts);
  assert.equal(result.status,403);
  assert(!('value' in result.body));
}
assert.equal(reads,0);
assert.deepEqual(request().body,{ok:true,value:fixtureKey});
const wifi = request({field:'wifi_password'});
assert.deepEqual(wifi.body,{ok:true,value:fixtureWifi});
assert.equal(wifi.headers['Cache-Control'],'no-store');
assert.equal(request({field:'arbitrary'}).status,400);
assert.equal(reads,2);
console.log('TesterTool secret handler policy: 8 denial cases, field allowlist, HTTPS success, no-store.');
