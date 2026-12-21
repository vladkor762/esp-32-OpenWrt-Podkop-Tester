import { readfile, popen } from 'fs';

function respond(h, code, reason, data) {
	h.status(code, reason);
	h.header('Cache-Control', 'no-store');
	h.header('X-Content-Type-Options', 'nosniff');
	h.prepare_content('application/json');
	print(sprintf('%.J', data));
}

// LuCI passes runtime.env as the ucode call() scope, not as an argument.
function reveal() {
	const h = http, c = ctx;
	const grant = c.authacl?.['access-group']?.['luci-app-testertool'];
	// Use uhttpd's real transport state, not headers sent by the client.
	let denial;
	if (h.getenv('HTTPS') != 'on')
		denial = 'https_required';
	else if (h.getenv('REQUEST_METHOD') != 'POST' || length(h.getenv('QUERY_STRING') ?? ''))
		denial = 'wrong_request';
	else if (c.authuser != 'root')
		denial = 'root_required';
	else if (!c.authsession || c.authsession != h.getcookie('sysauth_https'))
		denial = 'https_session_required';
	else if (!grant || !('write' in grant))
		denial = 'write_acl_required';
	else if (!c.authtoken || h.formvalue('token') != c.authtoken)
		denial = 'csrf_required';
	if (denial) {
		respond(h, 403, 'Forbidden', { ok: false, error: denial });
		return;
	}
	const field = h.formvalue('field');
	let value;
	if (field == 'api_key') {
		value = trim(readfile('/etc/testertool/token') ?? '');
		if (!match(value, /^[a-f0-9]{64}$/))
			value = null;
	}
	else if (field == 'wifi_password') {
		const proc = popen('/usr/sbin/testertoolctl secret-wifi', 'r');
		if (proc) {
			value = proc.read('all');
			if (proc.close() != 0 || length(value ?? '') > 63)
				value = null;
			else
				value ??= '';
		}
	}
	else {
		respond(h, 400, 'Bad Request', { ok: false, error: 'invalid_field' });
		return;
	}
	if (type(value) != 'string') {
		respond(h, 404, 'Not Found', { ok: false, error: 'unavailable' });
		return;
	}
	respond(h, 200, 'OK', { ok: true, value });
}

// LuCI loads function actions with require(), which expects a returned object.
return { reveal };
