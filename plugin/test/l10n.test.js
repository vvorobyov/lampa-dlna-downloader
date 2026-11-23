'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { load } = require('./lampa_stub');

const LANGS = ['ru', 'en', 'uk', 'be', 'zh', 'pt', 'bg', 'he', 'cs', 'ro', 'fr', 'pl', 'es'];

function registered(env) {
  assert.equal(env.Lampa.Lang.add.calls.length, 1);
  return env.Lampa.Lang.add.calls[0][0];
}

function placeholders(text) {
  return (text.match(/\{\w+\}/g) || []).sort();
}

test('every text is translated into every Lampa language with the same placeholders', () => {
  const texts = registered(load({ lang: 'ru' }));
  const keys = Object.keys(texts);
  assert.ok(keys.length > 50);
  keys.forEach((key) => {
    assert.match(key, /^lnd_/);
    assert.deepEqual(Object.keys(texts[key]).sort(), LANGS.slice().sort(), key);
    LANGS.forEach((code) => {
      assert.equal(typeof texts[key][code], 'string', key + ' ' + code);
      assert.ok(texts[key][code].length > 0, key + ' ' + code);
      assert.deepEqual(placeholders(texts[key][code]), placeholders(texts[key].ru), key + ' ' + code);
    });
  });
});

test('every service message code has a translation', () => {
  const fs = require('node:fs');
  const path = require('node:path');
  const source = fs.readFileSync(path.join(__dirname, '..', '..', 'app', 'messages.py'), 'utf8');
  const block = source.slice(source.indexOf('TEXTS'), source.indexOf('}\n'));
  const codes = Array.from(block.matchAll(/^\s+"(\w+)": "/gm), (m) => m[1]);
  assert.ok(codes.length > 20);
  const texts = registered(load({ lang: 'ru' }));
  codes.forEach((code) => assert.ok(texts['lnd_err_' + code], code));
});

test('texts follow the Lampa language', () => {
  const env = load({ lang: 'en', appready: true, activity: { movie: { id: 1, title: 'Dune' } } });
  const menu = [];
  env.window.lampac_online_context_menu.push(menu, { file: 'https://cdn.example/a.m3u8' }, { element: { title: 'x' } });
  assert.equal(menu[0].title, 'Download to DLNA');
  assert.equal(env.menuList.children[0].text(), 'Downloads');
  const settings = env.Lampa.SettingsApi;
  assert.equal(settings.addComponent.calls[0][0].name, 'DLNA downloads');
  assert.deepEqual(settings.addParam.calls.map((c) => c[0].field.name), ['"Download to DLNA" menu item', 'Server address']);

  env.menuList.children[0].trigger('hover:enter');
  env.requests[env.requests.length - 1].respond(200, [
    { id: 'A', status: 'downloading', display_name: 'A', progress: 42.7, speed_bps: 2621440, eta_seconds: 312,
      downloaded_bytes: 524288000, total_bytes: 3167703040 },
    { id: 'B', status: 'failed', display_name: 'B', error: 'Недостаточно места на диске: свободно 1.5 ГБ, нужно 4.0 ГБ',
      error_code: 'no_space', error_params: { free: '1.5', need: '4.0' } },
    { id: 'C', status: 'failed', display_name: 'C', error: 'ERROR: odd', error_code: null, error_params: {} },
  ]);
  const rows = env.lastScreen().render().findAll('lnd-downloads__item').map((r) => r.text());
  assert.deepEqual(rows, [
    'A · Downloading · 42% · 500 MB / 2.95 GB · 2.5 MB/s · 05:12 left',
    'B · Error: Not enough disk space: 1.5 GB free, 4.0 GB needed',
    'C · Error: ERROR: odd',
  ]);
});

test('service errors are shown in the Lampa language, unknown ones as sent', () => {
  [
    [{ status: 409, body: { detail: 'Уже скачано: Фильмы/X/X.mp4', code: 'already_done', params: { rel: 'Фильмы/X/X.mp4' } } },
      'Already downloaded: Фильмы/X/X.mp4'],
    [{ status: 422, body: { detail: 'Что-то новое', code: 'brand_new', params: {} } }, 'Что-то новое'],
    [{ status: 422, body: { detail: 'Старый сервис' } }, 'Старый сервис'],
    [{ status: 500, body: 'oops' }, 'DLNA server error: 500'],
    ['down', 'DLNA server unavailable'],
  ].forEach(([xhr, text]) => {
    const env = load({ lang: 'en', activity: { movie: { id: 1, title: 'Dune' } }, xhr: xhr });
    const menu = [];
    const params = { element: { title: 'x' } };
    env.window.lampac_online_context_menu.push(menu, { file: 'https://cdn.example/a.m3u8' }, params);
    env.window.lampac_online_context_menu.onSelect(menu[0], params);
    assert.deepEqual(env.notices(), [text], JSON.stringify(xhr));
  });
});

test('a language without the plugin texts falls back to Russian', () => {
  const env = load({ lang: 'xx', appready: true });
  assert.equal(env.menuList.children[0].text(), 'Загрузки');
});

test('Hebrew and Chinese texts are used as given', () => {
  assert.equal(load({ lang: 'he', appready: true }).menuList.children[0].text(), 'הורדות');
  assert.equal(load({ lang: 'zh', appready: true }).menuList.children[0].text(), '下载');
});
