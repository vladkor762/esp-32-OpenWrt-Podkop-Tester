'use strict';
'require view';
'require rpc';
'require ui';

const object = 'testertool';
const getInfo = rpc.declare({object, method:'info', reject:true});
const getNetworks = rpc.declare({object, method:'networks', reject:true});
const configure = rpc.declare({object, method:'configure', params:['network','profile'], reject:true});
const service = rpc.declare({object, method:'service', params:['action'], reject:true});
const rotate = rpc.declare({object, method:'rotate', reject:true});

const css = [
	'#tt-view{max-width:76rem;margin-inline:auto}',
	'#tt-view .tt-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,23rem),1fr));gap:1rem}',
	'#tt-view .tt-card{min-width:0;margin:0;padding:1.15rem;border:1px solid currentColor;border-color:color-mix(in srgb,currentColor 22%, transparent);border-radius:.7rem}',
	'#tt-view .tt-card h3{margin:0 0 .7rem}',
	'#tt-view .tt-wide{grid-column:1/-1}',
	'#tt-view .tt-service{display:flex;flex-direction:column;align-items:flex-start;gap:.55rem}',
	'#tt-view .tt-row{display:flex;align-items:center;gap:.45rem;flex-wrap:wrap;margin:.35rem 0 .6rem}',
	'#tt-view .tt-field{margin-block:.65rem;min-width:0}',
	'#tt-view .tt-field label{font-weight:bold;display:block;margin-bottom:.3rem}',
	'#tt-view .tt-value{min-width:0;flex:1 1 11rem;font-family:monospace;width:100%;margin:0}',
	'#tt-view .tt-chip{display:inline-block;border:1px solid currentColor;border-radius:99px;padding:.2rem .55rem}',
	'#tt-view .tt-hint{margin:.5rem 0 0;font-size:.95em}',
	'#tt-view .tt-notice:not(:empty){margin:.65rem 0;padding:.6rem;border-inline-start:3px solid currentColor}',
	'#tt-view textarea{resize:vertical;min-height:6rem;width:100%;font-family:monospace}'
].join('\n');

function ok(data) {
	if (!data || data.ok !== true) throw new Error(data && data.error || 'unavailable');
	return data;
}
function button(label, fn, cls) {
	const el = E('button', { type:'button', class:'btn cbi-button' + (cls ? ' ' + cls : '') }, label);
	el.addEventListener('click', fn);
	return el;
}
function row(children) { return E('div', {class:'tt-row'}, children); }
function hint(text) { return E('p', {class:'tt-hint'}, text); }
const signInHelp = 'Откройте LuCI по HTTPS в окне InPrivate и войдите под root. Переход с HTTP на HTTPS без нового входа не создаёт защищённую сессию.';
function card(title, children, wide) {
	return E('section', {class:'cbi-section tt-card' + (wide ? ' tt-wide' : '')}, [E('h3', {}, title), ...children]);
}
function field(id, label, content) {
	return E('div', {class:'tt-field'}, [E('label', {for:id}, label), content]);
}
function textInput(id, type) {
	return E('input', {id, type:type || 'text', class:'cbi-input-text tt-value',
		readonly:'readonly', autocomplete:'off', spellcheck:'false'});
}
function option(id, label) { return E('option', {value:id}, label); }
function select(id) { return E('select', {id, class:'cbi-input-select'}); }

async function copyField(input) {
	if (window.isSecureContext && navigator.clipboard) {
		try { await navigator.clipboard.writeText(input.value); return true; } catch (_) {}
	}
	input.focus();
	input.select();
	if (input.setSelectionRange) input.setSelectionRange(0, input.value.length);
	try { return document.execCommand('copy'); } catch (_) { return false; }
}

function confirm(title, message, action, fn) {
	const yes = button(action, () => { ui.hideModal(); fn(); }, 'cbi-button-negative');
	const no = button('Отмена', () => ui.hideModal());
	ui.showModal(title, [E('p', {}, message), row([no, yes])]);
}

async function secretRequest(field, signal) {
	const runtime = window.L;
	const token = runtime?.env?.token || runtime?.session?.getToken?.();
	if (typeof token !== 'string' || !token)
		throw new Error('Войдите в LuCI заново');
	const page = new window.URL(window.location.href);
	const path = page.pathname.replace(/\/+$/, '');
	if (!path.endsWith('/admin/services/TesterTool'))
		throw new Error('Откройте TesterTool из меню LuCI');
	if (page.protocol !== 'https:')
		throw new Error('Требуется HTTPS');
	const reply = await window.fetch(path + '/secrets', {
		method:'POST', credentials:'same-origin', cache:'no-store', redirect:'error', signal,
		headers:{'Content-Type':'application/x-www-form-urlencoded'},
		body:'token=' + encodeURIComponent(token) + '&field=' + encodeURIComponent(field)
	});
	if (!reply.ok) {
		let message = 'HTTP ' + reply.status;
		if (reply.status === 403) {
			if (reply.headers.get('x-luci-login-required'))
				message = 'Нужен новый вход по HTTPS';
			else if (reply.headers.get('content-type')?.includes('application/json')) {
				const labels = {
					https_required:'LuCI не распознала HTTPS',
					wrong_request:'Неверный формат запроса',
					root_required:'Требуется вход под root',
					https_session_required:'Нужен новый вход по HTTPS',
					write_acl_required:'Нет права на просмотр',
					csrf_required:'Сессия не прошла проверку CSRF'
				};
				try {
					const reason = (await reply.json())?.error;
					if (Object.hasOwn(labels, reason)) message = labels[reason];
				} catch (_) {}
			} else if (reply.headers.get('content-type')?.includes('text/html')) {
				try {
					const html = await reply.text();
					if (/csrf|invalid token|form token mismatch|submitted security token|security token is invalid|несоответствие маркеров формы|маркер безопасности недействителен|токен безопасности|защитн(?:ый|ого) токен/i.test(html))
						message = 'LuCI отклонила CSRF-токен';
				} catch (_) {}
			}
		}
		throw new Error(message);
	}
	let result;
	try { result = await reply.json(); } catch (_) { throw new Error('Неожиданный ответ LuCI'); }
	if (!result || result.ok !== true || typeof result.value !== 'string')
		throw new Error('Значение недоступно');
	return result.value;
}

return view.extend({
	load() {
		return Promise.all([getInfo().then(ok), getNetworks().then(ok)]).catch(() => null);
	},
	render(data) {
		const host = E('div', {id:'tt-view'}, [
			E('style', {}, css),
			E('h2', {}, 'TesterTool'),
			hint('Управление сервисом OpenWrt и параметры подключения ESP32.')
		]);
		const notice = E('p', {class:'tt-notice',role:'status','aria-live':'polite'});
		host.appendChild(notice);
		const tell = message => { notice.textContent = message; };
		if (!data) {
			host.appendChild(card('Сервис недоступен', [
				hint('Проверьте установку TesterTool и права доступа к LuCI.'),
				row([button('Повторить', () => location.reload())])
			]));
			return host;
		}

		const [status, inventory] = data;
		const candidates = Array.isArray(inventory.networks) ? inventory.networks : [];
		const currentNetwork = status.network || '';
		const currentProfile = status.ssid_profile || '';
		const bound = candidates.find(item => item.name === currentNetwork);
		const selectedWifi = bound && Array.isArray(bound.ssids) &&
			bound.ssids.find(ssid => ssid.id === currentProfile);
		const actualSsid = status.ssid || (selectedWifi ? selectedWifi.name : '');
		const canReveal = location.protocol === 'https:' && status.secrets_web === true;
		let changing = false;
		const run = async (label, action) => {
			if (changing) return;
			changing = true;
			tell(label);
			try { await action().then(ok); location.reload(); }
			catch (_) { tell('Не удалось применить действие. Проверьте права и состояние сервиса.'); }
			finally { changing = false; }
		};
		const actions = {start:'Запуск…', stop:'Остановка…', restart:'Перезапуск…',
			enable:'Включение автозапуска…', disable:'Отключение автозапуска…'};
		const control = (label, code, cls) =>
			button(label, () => run(actions[code], () => service(code)), cls);
		const restart = control('Перезапустить','restart','cbi-button-apply');
		restart.disabled = !status.running;
		const serviceActions = E('div', {class:'tt-service'}, [
			E('span', {class:'tt-chip'}, status.running ? '● Сервис работает' : '○ Сервис остановлен'),
			E('span', {class:'tt-chip'}, status.enabled ? 'Автозапуск включён' : 'Автозапуск выключен'),
			restart,
			status.running ?
				button('Остановить', () => confirm('Остановить TesterTool?',
					'Пульт потеряет доступ к API. Podkop продолжит работать.', 'Остановить',
					() => run(actions.stop, () => service('stop'))), 'cbi-button-negative') :
				control('Запустить','start','cbi-button-apply'),
			status.enabled ? control('Выключить автозапуск','disable') :
				control('Включить автозапуск','enable')
		]);

		const iface = select('tt-network');
		iface.replaceChildren(option('', 'Выберите локальную сеть'), ...candidates.map(item =>
			option(item.name, item.name + ' · ' + item.ip)));
		iface.value = bound ? currentNetwork : '';
		const wifi = select('tt-wifi');
		const apply = button('Применить', () => {
			const target = candidates.find(item => item.name === iface.value);
			if (!target || (wifi.value && !target.ssids.some(item => item.id === wifi.value))) return;
			run('Применение привязки…', () => configure(iface.value, wifi.value));
		}, 'cbi-button-apply');
		const setApply = () => {
			apply.disabled = !iface.value || (iface.value === currentNetwork && wifi.value === currentProfile);
		};
		const updateWifi = preferred => {
			const target = candidates.find(item => item.name === iface.value);
			const choices = target && Array.isArray(target.ssids) ? target.ssids : [];
			wifi.replaceChildren(option('', 'Без выбранного SSID'),
				...choices.map(item => option(item.id, item.name + (item.open ? ' · открытая' : ''))));
			wifi.value = choices.some(item => item.id === preferred) ? preferred : '';
			wifi.disabled = !choices.length;
			setApply();
		};
		iface.addEventListener('change', () => updateWifi(iface.value === currentNetwork ? currentProfile : ''));
		wifi.addEventListener('change', setApply);
		updateWifi(currentProfile);

		const copyNamed = (id, label, value, multiline) => {
			const input = multiline ? E('textarea', {id,rows:5,readonly:'readonly',spellcheck:'false'}) : textInput(id);
			input.value = value || '';
			input.placeholder = 'Не настроено';
			const copy = button('Копировать', async () => {
				tell(await copyField(input) ? label + ': скопировано.' : 'Текст выделен. Скопируйте его вручную.');
			});
			copy.disabled = !input.value;
			return field(id, label, row([input, copy]));
		};

		const preference = 'testertool.hide-credentials';
		const hideSecrets = E('input', {id:'tt-hide-credentials',type:'checkbox'});
		try { hideSecrets.checked = window.localStorage.getItem(preference) === '1'; }
		catch (_) { hideSecrets.checked = false; }
		hideSecrets.disabled = !canReveal;
		const hidden = () => !canReveal || hideSecrets.checked;

		const secret = (id, label, name, available) => {
			const input = textInput(id, 'password');
			let pending = null;
			const copy = button('Копировать', async () => {
				if (hidden() || !input.value) return;
				tell(await copyField(input) ? label + ': скопировано.' : 'Текст выделен. Скопируйте его вручную.');
			});
			const clear = () => {
				if (pending) pending.abort();
				pending = null;
				input.type = 'password';
				input.value = '';
				input.placeholder = available ? 'Скрыто' : 'Не задано';
				copy.disabled = true;
			};
			const show = async () => {
				clear();
				if (hidden() || !available) return;
				const request = new AbortController();
				pending = request;
				input.placeholder = 'Загрузка…';
				try {
					const value = await secretRequest(name, request.signal);
					if (pending !== request || hidden()) return;
					if (!value) { input.placeholder = 'Не задано'; return; }
					input.type = 'text';
					input.value = value;
					copy.disabled = false;
				} catch (error) {
					if (pending === request && !hidden()) {
						const reason = String(error?.message || '');
						const known = /^(?:HTTP [1-5][0-9]{2}|Войдите в LuCI заново|Откройте TesterTool из меню LuCI|Требуется HTTPS|Неожиданный ответ LuCI|Значение недоступно|LuCI не распознала HTTPS|Неверный формат запроса|Требуется вход под root|Нужен новый вход по HTTPS|Нет права на просмотр|Сессия не прошла проверку CSRF|LuCI отклонила CSRF-токен)$/;
						input.placeholder = known.test(reason) ? reason : 'Запрос не отправлен';
						if (/вход по HTTPS|войдите в LuCI заново|CSRF/i.test(reason)) tell(signInHelp);
					}
				} finally {
					if (pending === request) pending = null;
				}
			};
			clear();
			return {show, clear, element:field(id, label, row(canReveal ? [input, copy] : [input]))};
		};

		const rotateButton = button('Заменить ключ API', () => confirm('Заменить ключ API?',
			'Текущий ключ сразу перестанет работать. Обновите ключ в профиле ESP32.',
			'Заменить', () => run('Замена ключа…', rotate)), 'cbi-button-negative');
		const wifiSecret = secret('tt-wifi-key','Пароль Wi-Fi','wifi_password',
			!!(selectedWifi && !selectedWifi.open));
		const apiSecret = secret('tt-api-key','Ключ API','api_key', status.token_set === true);
		const credentials = [wifiSecret, apiSecret];
		const updateVisibility = () => {
			for (const item of credentials) {
				if (hidden()) item.clear();
				else item.show();
			}
		};
		hideSecrets.addEventListener('change', () => {
			try { window.localStorage.setItem(preference, hideSecrets.checked ? '1' : '0'); } catch (_) {}
			updateVisibility();
		});
		window.addEventListener('pagehide', () => credentials.forEach(item => item.clear()));
		window.addEventListener('pageshow', event => { if (event.persisted) updateVisibility(); });
		const setup = [
			row([E('label', {for:'tt-hide-credentials'}, [hideSecrets, ' Скрыть пароль и API ключ'])]),
			copyNamed('tt-ssid','Имя сети (SSID)', actualSsid),
			wifiSecret.element,
			copyNamed('tt-url','Адрес API', status.ip ? 'https://' + status.ip + ':8443/cgi-bin/testertool' : ''),
			apiSecret.element,
			copyNamed('tt-cert','Сертификат PEM', status.certificate, true),
			row([rotateButton])
		];
		if (!canReveal) setup.push(E('p', {class:'tt-hint'}, [
			'Ключ и пароль доступны только через защищённую страницу или по SSH: ',
			E('code', {}, 'testertoolctl show')
		]));
		else setup.push(hint('Настройка видимости сохраняется только в этом браузере.'), hint(signInHelp));

		host.appendChild(E('div', {class:'tt-grid'}, [
			card('Сервис', [serviceActions]),
			card('Сеть пульта', [
				field('tt-network','Интерфейс OpenWrt',iface),field('tt-wifi','Сеть Wi-Fi 2,4 ГГц (SSID)',wifi),row([apply]),
				hint('Выбор не меняет Wi-Fi и не изолирует SSID, если они используют один интерфейс.'),
				hint('Если сменится IP, обновите адрес и сертификат в ESP32.')
			]),
			card('Настройка ESP32',setup,true)
		]));
		updateVisibility();
		return host;
	},
	handleSaveApply:null,
	handleSave:null,
	handleReset:null
});
