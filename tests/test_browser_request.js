/* Verify the actual browser fetch function, including LuCI's native 403 pages. */
'use strict';
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');

const file = path.join(__dirname, '../router/luci-root/www/luci-static/resources/view/testertool/settings.js');
const source = fs.readFileSync(file, 'utf8');
const read = new Function('window', source.slice(source.indexOf('async function secretRequest('),
  source.indexOf('return view.extend')) + '\nreturn secretRequest;');

async function run({mode='https', token='fixture', status=200, headers={}, body={ok:true,value:'fake'}, expected, count=1} = {}) {
  let calls = 0;
  const w = { URL, location:{href: mode + '://openwrt.lan/cgi-bin/luci/admin/services/TesterTool'},
    L:{env:{token}}, fetch:async (url, opts) => {
      ++calls;
      assert.equal(url, '/cgi-bin/luci/admin/services/TesterTool/secrets');
      assert.equal(opts.method, 'POST');
      assert.equal(opts.credentials, 'same-origin');
      assert.equal(opts.cache, 'no-store');
      assert.equal(opts.body, 'token=fixture&field=api_key');
      return {ok:status===200,status,headers:{get:k=>headers[k]},json:async()=>body,text:async()=>body};
    } };
  const operation = read(w)('api_key', undefined);
  if (expected) await assert.rejects(operation, e => e.message === expected);
  else assert.equal(await operation,'fake');
  assert.equal(calls,count);
}

(async () => {
  await run();
  await run({mode:'http',expected:'Требуется HTTPS',count:0});
  await run({token:'',expected:'Войдите в LuCI заново',count:0});
  await run({status:403,headers:{'x-luci-login-required':'yes'},expected:'Нужен новый вход по HTTPS'});
  await run({status:403,headers:{'content-type':'application/json'},body:{error:'https_session_required'},expected:'Нужен новый вход по HTTPS'});
  for (const body of ['Form token mismatch', 'The submitted security token is invalid', 'Несоответствие маркеров формы', 'Предоставленный маркер безопасности недействителен']) {
    await run({status:403,headers:{'content-type':'text/html'},body,expected:'LuCI отклонила CSRF-токен'});
  }
  await run({status:403,expected:'HTTP 403'});
  console.log('Browser secret request: 10 cases passed.');
})().catch(err => {console.error(err);process.exitCode=1;});
