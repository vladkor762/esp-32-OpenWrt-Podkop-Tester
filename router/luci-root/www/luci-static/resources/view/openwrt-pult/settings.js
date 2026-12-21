'use strict';
'require view';
'require rpc';
'require ui';

const object = 'openwrt-pult';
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

async function secretRequest(field) {
	const reply = await fetch(L.url('admin', 'services', 'TesterTool', 'secrets'), {
		method:'POST', credentials:'same-origin', cache:'no-store', redirect:'error',
		body:new URLSearchParams({token:L.session.getToken(), field})
	});
	if (!reply.ok) throw new Error('secret_unavailable');
	const result = ok(await reply.json());
	if (typeof result.value !== 'string') throw new Error('invalid_secret');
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
		const serviceButtons = status.running ? [
			control('Перезапустить','restart','cbi-button-apply'),
			button('Остановить', () => confirm('Остановить TesterTool?',
				'Пульт потеряет доступ к API. Podkop продолжит работать.', 'Остановить',
				() => run(actions.stop, () => service('stop'))), 'cbi-button-negative')
		] : [control('Запустить','start','cbi-button-apply')];
		const stats = row([
			E('span', {class:'tt-chip'}, status.running ? '● Сервис работает' : '○ Сервис остановлен'),
			E('span', {class:'tt-chip'}, status.enabled ? 'Автозапуск включён' : 'Автозапуск выключен')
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

		const secret = (id, label, name, available) => {
			const input = textInput(id, 'password');
			input.placeholder = available ? 'Скрыто' : 'Не задано';
			let timer, serial = 0;
			const flip = button('Показать', async () => {
				if (input.value) { clear(); return; }
				const mine = ++serial;
				flip.disabled = true;
				try {
					const value = await secretRequest(name);
					if (mine !== serial) return;
					if (!value) { tell(label + ': не задан.'); return; }
					input.value = value;
					input.type = 'text';
					flip.textContent = 'Скрыть';
					copy.disabled = false;
					timer = window.setTimeout(clear, 30000);
				} catch (_) { if (mine === serial) tell('Ключ или пароль недоступен. Проверьте права и HTTPS.'); }
				finally { if (mine === serial) flip.disabled = false; }
			});
			const copy = button('Копировать', async () => {
				if (input.value) tell(await copyField(input) ? label + ': скопировано.' : 'Текст выделен. Скопируйте его вручную.');
			});
			function clear() {
				++serial;
				window.clearTimeout(timer);
				input.value = '';
				input.type = 'password';
				flip.textContent = 'Показать';
				flip.disabled = !canReveal || !available;
				copy.disabled = true;
			}
			clear();
			window.addEventListener('pagehide', clear, {once:true});
			return field(id, label, row(canReveal ? [input, flip, copy] : [input]));
		};

		const rotateButton = button('Заменить ключ API', () => confirm('Заменить ключ API?',
			'Текущий ключ сразу перестанет работать. Обновите ключ в профиле ESP32.',
			'Заменить', () => run('Замена ключа…', rotate)), 'cbi-button-negative');
		const setup = [
			copyNamed('tt-ssid','Имя сети (SSID)', actualSsid),
			secret('tt-wifi-key','Пароль Wi-Fi','wifi_password', !!(selectedWifi && !selectedWifi.open)),
			copyNamed('tt-url','Адрес API', status.ip ? 'https://' + status.ip + ':8443/cgi-bin/pult' : ''),
			secret('tt-api-key','Ключ API','api_key', status.token_set === true),
			copyNamed('tt-cert','Сертификат PEM', status.certificate, true),
			row([rotateButton])
		];
		if (!canReveal) setup.push(E('p', {class:'tt-hint'}, [
			'Ключ и пароль доступны только через защищённую страницу или по SSH: ',
			E('code', {}, 'openwrt-pultctl show')
		]));
		else setup.push(hint('Показанные ключ и пароль скрываются через 30 секунд.'));

		host.appendChild(E('div', {class:'tt-grid'}, [
			card('Сервис', [stats,row(serviceButtons),row([
				status.enabled ? control('Выключить автозапуск','disable') : control('Включить автозапуск','enable')
			])]),
			card('Сеть пульта', [
				field('tt-network','Интерфейс OpenWrt',iface),field('tt-wifi','Сеть Wi-Fi 2,4 ГГц (SSID)',wifi),row([apply]),
				hint('Выбор не меняет Wi-Fi и не изолирует SSID, если они используют один интерфейс.'),
				hint('Если сменится IP, обновите адрес и сертификат в ESP32.')
			]),
			card('Настройка ESP32',setup,true)
		]));
		return host;
	},
	handleSaveApply:null,
	handleSave:null,
	handleReset:null
});
