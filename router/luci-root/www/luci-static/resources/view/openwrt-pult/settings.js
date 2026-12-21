'use strict';
'require view';
'require rpc';
'require ui';

const object = 'openwrt-pult';
const info = rpc.declare({ object, method: 'info', reject: true });
const networks = rpc.declare({ object, method: 'networks', reject: true });
const reveal = rpc.declare({ object, method: 'reveal', reject: true });
const rotate = rpc.declare({ object, method: 'rotate', reject: true });
const bind = rpc.declare({ object, method: 'set_network', params: ['network'], reject: true });

function requireSuccess(response) {
	if (!response || response.ok !== true)
		throw new Error(response && response.error || 'unavailable');
	return response;
}

function failure(title) {
	ui.addNotification(null, E('p', {}, title), 'danger');
}

function textbox(value, attrs) {
	return E('input', Object.assign({
		type: 'text', class: 'cbi-input-text', readonly: 'readonly', spellcheck: 'false',
		autocomplete: 'off', style: 'width:100%;font-family:monospace',
		value
	}, attrs || {}));
}

function section(title, content) {
	return E('div', { class: 'cbi-section' }, [E('h3', {}, title), ...content]);
}

return view.extend({
	load() {
		return Promise.all([info().then(requireSuccess), networks().then(requireSuccess)])
			.catch(() => null);
	},

	render(data) {
		const title = E('h2', {}, 'TesterTool');
		if (!data)
			return E('div', {}, [title, E('div', { class: 'alert-message warning' },
				'Сервис TesterTool не отвечает. Проверьте установку модуля rpcd и права доступа.')]);

		const [status, inventory] = data;
		const candidates = Array.isArray(inventory.networks) ? inventory.networks : [];
		const current = status.network || '';
		const select = E('select', {
			id: 'tester-network', class: 'cbi-input-select'
		}, [E('option', { value: '' }, 'Выберите сеть'), ...candidates.map(item => {
			const ssids = Array.isArray(item.ssids) && item.ssids.length ? ' · ' + item.ssids.join(', ') : '';
			return E('option', { value: item.name }, item.name + ' · ' + item.ip + ssids);
		})]);
		select.value = candidates.some(item => item.name === current) ? current : '';
		const apply = E('button', { type: 'button', class: 'btn cbi-button cbi-button-apply' }, 'Применить');
		const updateApply = () => { apply.disabled = !select.value || select.value === current; };
		updateApply();
		select.addEventListener('change', updateApply);

		apply.addEventListener('click', () => {
			const selected = select.value;
			if (!selected || !candidates.some(item => item.name === selected)) return;
			apply.disabled = select.disabled = true;
			apply.textContent = 'Применяется…';
			bind(selected).then(requireSuccess).then(() => location.reload()).catch(() => {
				select.disabled = false;
				apply.textContent = 'Применить';
				updateApply();
				failure('Привязку не удалось применить. Выберите запущенную локальную сеть со статическим IPv4.');
			});
		});

		const isHttps = location.protocol === 'https:';
		const token = textbox('', {
			'aria-label': 'Ключ API', placeholder: status.token_set ? 'Ключ скрыт' : 'Ключ не создан'
		});
		let expires = null;
		const show = E('button', { type: 'button', class: 'btn cbi-button' }, 'Показать ключ');
		const change = E('button', { type: 'button', class: 'btn cbi-button cbi-button-negative' }, 'Заменить ключ');
		show.disabled = !status.token_set || !isHttps;
		change.disabled = !isHttps;
		const clear = () => {
			if (expires !== null) window.clearTimeout(expires);
			expires = null;
			token.value = '';
			show.textContent = 'Показать ключ';
		};
		window.addEventListener('pagehide', clear, { once: true });
		show.addEventListener('click', () => {
			if (token.value) { clear(); return; }
			show.disabled = true;
			reveal().then(requireSuccess).then(result => {
				if (!/^[a-f0-9]{64}$/.test(result.token || '')) throw new Error('invalid_token');
				token.value = result.token;
				show.textContent = 'Скрыть ключ';
				token.focus();
				token.select();
				expires = window.setTimeout(clear, 30000);
			}).catch(() => failure('Ключ недоступен. Проверьте права доступа и установку сервиса.'))
				.finally(() => { show.disabled = !isHttps; });
		});

		change.addEventListener('click', () => {
			const y = E('button', { type: 'button', class: 'btn cbi-button cbi-button-negative' }, 'Заменить');
			const n = E('button', { type: 'button', class: 'btn cbi-button' }, 'Отмена');
			n.addEventListener('click', () => ui.hideModal());
			y.addEventListener('click', () => {
				y.disabled = n.disabled = change.disabled = show.disabled = true;
				clear();
				rotate().then(requireSuccess).then(() => location.reload()).catch(() => {
					ui.hideModal();
					change.disabled = !isHttps;
					show.disabled = !status.token_set || !isHttps;
					failure('Не удалось заменить ключ. Проверьте состояние сервиса.');
				});
			});
			ui.showModal('Заменить ключ API?', [
				E('p', {}, 'Старый ключ сразу перестанет работать. Сохраните новый ключ в профиле ESP32.'),
				E('div', { class: 'right' }, [n, ' ', y])
			]);
		});

		const url = status.ip ? 'https://' + status.ip + ':8443/cgi-bin/pult' : '';
		const cert = E('textarea', {
			rows: 5, readonly: 'readonly', spellcheck: 'false', 'aria-label': 'Сертификат PEM',
			style: 'width:100%;font-family:monospace'
		});
		cert.value = status.certificate || '';

		return E('div', {}, [
			title,
			section('Состояние', [
				E('p', {}, ['Сервис: ', E('strong', {}, status.running ? 'работает' : 'не запущен')]),
				E('label', {}, ['Адрес API', textbox(url, { placeholder: 'Не настроен' })])
			]),
			section('Сеть пульта', [
				E('p', {}, ['Текущая сеть: ', E('strong', {}, current || 'не настроена')]),
				E('label', { for: 'tester-network' }, 'Локальная сеть / адрес / SSID 2,4 ГГц'),
				E('p', {}, [select, ' ', apply]),
				E('p', {}, 'Выбор привязывает только API TesterTool. Wi‑Fi, пароли и настройки OpenWrt не меняются. Если несколько SSID используют одну локальную сеть, выбор не разделяет их.'),
				E('p', {}, 'При смене адреса обновите адрес API и сертификат в профиле ESP32.')
			]),
			section('Подключение ESP32', [
				isHttps ? E('p', {}, 'Ключ показывается на 30 секунд. Не отправляйте его в чат и не публикуйте.') :
					E('p', { class: 'alert-message warning' }, 'Откройте LuCI по HTTPS, чтобы показать или заменить ключ.'),
				token,
				E('p', {}, [show, ' ', change]),
				E('label', {}, ['Сертификат PEM', cert])
			])
		]);
	},
	handleSaveApply: null,
	handleSave: null,
	handleReset: null
});
