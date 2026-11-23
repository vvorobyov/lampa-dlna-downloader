'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { load } = require('./lampa_stub');

test('settings section and its params are registered', () => {
  const env = load({ server: 'http://nas:8787' });
  assert.deepEqual(env.Lampa.SettingsApi.addComponent.calls.length, 1);
  const component = env.Lampa.SettingsApi.addComponent.calls[0][0];
  assert.equal(component.component, 'lnd');
  assert.equal(component.name, 'DLNA загрузки');
  assert.equal(typeof component.icon, 'string');

  const params = env.Lampa.SettingsApi.addParam.calls.map(function (c) { return c[0]; });
  assert.deepEqual(params.map(function (p) {
    return [p.component, p.param.name, p.param.type, p.param.default, p.field.name];
  }), [
    ['lnd', 'lnd_menu_enabled', 'trigger', true, 'Пункт «Скачать в DLNA» в меню'],
    ['lnd', 'lnd_server', 'input', 'http://nas:8787', 'Адрес сервера'],
  ]);
  assert.equal(params[1].param.values, '');
  assert.equal(params[1].param.placeholder, 'http://nas:8787');
});

test('settings are registered once even if the plugin loads twice', () => {
  const env = load();
  env.reload();
  assert.equal(env.Lampa.SettingsApi.addComponent.calls.length, 1);
  assert.equal(env.Lampa.SettingsApi.addParam.calls.length, 2);
});

test('settings change server used for requests', () => {
  const env = load({ appready: true, server: 'http://nas:8787' });
  env.menuList.children[0].trigger('hover:enter');
  assert.equal(env.requests[0].url, 'http://nas:8787/api/downloads');

  // What Lampa stores when the user edits the "Адрес сервера" field.
  env.Lampa.Storage.set('lnd_server', 'http://10.0.0.7:8787');
  env.tick();
  env.requests[0].respond(200, []);
  env.tick();
  assert.equal(env.requests[env.requests.length - 1].url, 'http://10.0.0.7:8787/api/downloads');

  const menu = [];
  const params = { element: { title: 'x' } };
  env.window.lampac_online_context_menu.push(menu, { file: 'https://cdn.example/a.m3u8' }, params);
  env.window.lampac_online_context_menu.onSelect(menu[0], params);
  assert.equal(env.requests[env.requests.length - 1].url, 'http://10.0.0.7:8787/api/downloads');
  assert.equal(env.requests[env.requests.length - 1].method, 'POST');
});

test('a server address without a scheme gets http://', () => {
  const env = load({ appready: true, storage: { lnd_server: ' 192.168.1.5:8787/ ' } });
  env.menuList.children[0].trigger('hover:enter');
  assert.equal(env.requests[0].url, 'http://192.168.1.5:8787/api/downloads');
});

test('a server address with https is kept', () => {
  const env = load({ appready: true, storage: { lnd_server: 'https://nas.example//' } });
  env.menuList.children[0].trigger('hover:enter');
  assert.equal(env.requests[0].url, 'https://nas.example/api/downloads');
});

test('turning the item off in settings removes it from the long-press menu', () => {
  const env = load();
  env.Lampa.Storage.set('lnd_menu_enabled', false);
  const menu = [];
  env.window.lampac_online_context_menu.push(menu, { file: 'https://cdn.example/a.m3u8' }, { element: { title: 'x' } });
  assert.equal(menu.length, 0);
});

test('missing SettingsApi does not break the long-press item', () => {
  const env = load({ noUi: true });
  const menu = [];
  env.window.lampac_online_context_menu.push(menu, { file: 'https://cdn.example/a.m3u8' }, { element: { title: 'x' } });
  assert.equal(menu.length, 1);
});
