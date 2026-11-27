'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { load, lampaHash } = require('./lampa_stub');

const EXPIRED = 'Ссылка устарела, отправьте заново из Lampa';

// Values made inside the plugin's vm context have that context's prototypes.
function plain(value) {
  return JSON.parse(JSON.stringify(value));
}

function task(fields) {
  return Object.assign({
    id: 'T1',
    status: 'queued',
    display_name: 'Дюна: Часть вторая (2024)',
    progress: 0,
    downloaded_bytes: 0,
    total_bytes: null,
    speed_bps: null,
    eta_seconds: null,
    error: null,
    tmdb_id: 693134,
    media_type: 'movie',
    season: null,
    episode: null,
    voice_name: null,
  }, fields);
}

// Loads the plugin with the interface ready and opens the downloads screen from the menu.
function openScreen(options) {
  const env = load(Object.assign({ appready: true }, options || {}));
  env.menuList.children[0].trigger('hover:enter');
  return env;
}

function downloadRequests(env) {
  return env.requests.filter(function (r) { return r.method === 'GET' && /\/api\/downloads$/.test(r.url); });
}

function lastDownloadRequest(env) {
  const list = downloadRequests(env);
  return list[list.length - 1];
}

function rows(env) {
  return env.lastScreen().render().findAll('lnd-downloads__item');
}

function rowTexts(env) {
  return rows(env).map(function (r) { return r.text(); });
}

function screenText(env) {
  return env.lastScreen().render().text();
}

test('menu item is added once after the app is ready and opens the screen', () => {
  const env = load();
  assert.equal(env.menuList.children.length, 0);
  env.sendApp('ready');
  env.reload();
  env.sendApp('ready');
  assert.equal(env.menuList.children.length, 1);
  const item = env.menuList.children[0];
  assert.ok(item.hasClass('menu__item'));
  assert.ok(item.hasClass('selector'));
  assert.equal(item.findAll('menu__text')[0].text(), 'Загрузки');

  item.trigger('hover:enter');
  assert.deepEqual(plain(env.Lampa.Activity.push.calls[0][0]), { component: 'lnd_downloads', title: 'Загрузки', url: '' });
  assert.equal(env.Lampa.Component.add.calls[0][0], 'lnd_downloads');
});

test('menu item is added at once when the app is already ready', () => {
  const env = load({ appready: true });
  assert.equal(env.menuList.children.length, 1);
  assert.equal(env.Lampa.Listener.follow.calls.filter(function (c) { return c[0] === 'app'; }).length, 0);
});

test('polls every 3s only while active', () => {
  const env = openScreen();
  assert.equal(downloadRequests(env).length, 1);
  assert.equal(env.activeIntervals().length, 1);
  assert.equal(env.activeIntervals()[0].ms, 10000);

  lastDownloadRequest(env).respond(200, []);
  env.tick();
  assert.equal(downloadRequests(env).length, 2);

  // A request still waiting for an answer is not doubled by the next tick.
  env.tick();
  assert.equal(downloadRequests(env).length, 2);
  lastDownloadRequest(env).respond(200, []);

  // Another screen on top pauses polling; coming back starts exactly one timer again.
  env.lastScreen().pause();
  assert.equal(env.activeIntervals().length, 0);
  env.lastScreen().start();
  env.lastScreen().start();
  assert.equal(env.activeIntervals().length, 1);

  const before = downloadRequests(env).length;
  lastDownloadRequest(env).respond(200, []);
  env.lastScreen().destroy();
  assert.equal(env.activeIntervals().length, 0);
  env.tick();
  assert.equal(downloadRequests(env).length, before);
});

test('an answer that comes after destroy changes nothing', () => {
  const env = openScreen();
  env.lastScreen().destroy();
  assert.doesNotThrow(() => lastDownloadRequest(env).respond(200, [task({})]));
  assert.equal(env.lastScreen().render().children.length, 0);
});

test('renders russian statuses', () => {
  const env = openScreen();
  lastDownloadRequest(env).respond(200, [
    task({ id: 'A', status: 'queued', display_name: 'A' }),
    task({ id: 'B', status: 'downloading', display_name: 'B', progress: 42.7, speed_bps: 2621440, eta_seconds: 312,
      downloaded_bytes: 1342177280, total_bytes: 3167703040 }),
    task({ id: 'C', status: 'processing', display_name: 'C', progress: 100 }),
    task({ id: 'D', status: 'done', display_name: 'D', progress: 100, downloaded_bytes: 3243470312, total_bytes: 3243470312 }),
    task({ id: 'E', status: 'failed', display_name: 'E', error: EXPIRED }),
    task({ id: 'F', status: 'canceled', display_name: 'F' }),
    task({ id: 'G', status: 'downloading', display_name: 'G', progress: 5, speed_bps: 1048576, eta_seconds: 3725,
      downloaded_bytes: 891289600, total_bytes: null }),
    task({ id: 'H', status: 'deleting', display_name: 'H', progress: 30 }),
  ]);
  assert.deepEqual(rowTexts(env), [
    'A · В очереди · 0%',
    'B · Загружается · 42% · 1.25 ГБ / 2.95 ГБ · 2.5 МБ/с · осталось 05:12',
    'C · Обработка · 100%',
    'D · Готово · 3.02 ГБ',
    'E · Ошибка: ' + EXPIRED,
    'F · Отменено',
    'G · Загружается · 5% · 850 МБ / ? · 1.0 МБ/с · осталось 1:02:05',
    'H · Удаляется',
  ]);
  assert.ok(rowTexts(env)[4].indexOf('Ошибка: Ссылка устарела, отправьте заново из Lampa') !== -1);
});

test('a refresh asked for during a pending request runs after it', () => {
  const env = actionTitles(null, { id: 'T9', status: 'done' }).env;
  env.tick();
  const pending = lastDownloadRequest(env);
  const before = downloadRequests(env).length;
  env.choose('Удалить из списка');
  env.requests[env.requests.length - 1].respond(204, '');
  // The delete finished while the list request was still out: no second request in parallel.
  assert.equal(downloadRequests(env).length, before);
  pending.respond(200, [task({ id: 'T9', status: 'done' })]);
  assert.equal(downloadRequests(env).length, before + 1);
  lastDownloadRequest(env).respond(200, []);
  assert.equal(screenText(env), 'Загрузок пока нет');
  assert.equal(downloadRequests(env).length, before + 1);
});

test('unknown statuses can only be removed or opened', () => {
  assert.deepEqual(actionTitles(null, { status: 'mystery' }).titles, ['Открыть карточку', 'Удалить из списка']);
});

test('watch never offers the download menu, even for a foreign host', () => {
  const env = actionTitles(null, { id: 'T3', status: 'done' }).env;
  env.choose('Смотреть');
  env.requests[env.requests.length - 1].respond(200, [
    { task_id: 'T3', status: 'done', stream_url: 'https://public.example.com/dlna/stream?path=dune' },
  ]);
  assert.equal(env.selects.length, 1);
  assert.equal(env.origPlay.calls.length, 1);
  assert.equal(env.origPlay.calls[0][0].url, 'https://public.example.com/dlna/stream?path=dune');
});

test('rows are updated in place on refresh', () => {
  const env = openScreen();
  lastDownloadRequest(env).respond(200, [task({ id: 'A', status: 'downloading', progress: 10 })]);
  const row = rows(env)[0];
  env.tick();
  lastDownloadRequest(env).respond(200, [task({ id: 'A', status: 'downloading', progress: 20 })]);
  assert.equal(rows(env)[0], row);
  assert.equal(row.text(), 'Дюна: Часть вторая (2024) · Загружается · 20%');
});

test('empty list and unreachable server show a message instead of rows', () => {
  const env = openScreen();
  lastDownloadRequest(env).respond(200, []);
  assert.equal(rows(env).length, 0);
  assert.equal(screenText(env), 'Загрузок пока нет');

  env.tick();
  lastDownloadRequest(env).respond(200, [task({})]);
  assert.equal(rows(env).length, 1);

  env.tick();
  lastDownloadRequest(env).fail();
  assert.equal(rows(env).length, 0);
  assert.equal(screenText(env), 'DLNA-сервер недоступен');
  assert.deepEqual(env.notices(), []);
});

test('the screen registers a content controller and focuses rows when data arrives', () => {
  const env = openScreen();
  const calls = env.Lampa.Controller.added.content;
  assert.ok(calls && typeof calls.toggle === 'function');
  assert.equal(typeof calls.up, 'function');
  assert.equal(typeof calls.down, 'function');
  calls.back();
  assert.equal(env.Lampa.Activity.backward.calls.length, 1);

  const before = env.Lampa.Controller.collectionSet.calls.length;
  lastDownloadRequest(env).respond(200, [task({})]);
  assert.ok(env.Lampa.Controller.collectionSet.calls.length > before);
  assert.equal(env.lastScreen().activity.loader.calls.slice(-1)[0][0], false);
});

function actionTitles(env, fields) {
  const fresh = env || openScreen();
  lastDownloadRequest(fresh).respond(200, [task(fields)]);
  rows(fresh)[0].trigger('hover:enter');
  return { env: fresh, titles: plain(fresh.lastSelect().items.map(function (i) { return i.title; })) };
}

test('actions depend on status', () => {
  assert.deepEqual(actionTitles(null, { status: 'done' }).titles,
    ['Смотреть', 'Открыть карточку', 'Удалить из списка', 'Удалить вместе с файлом']);
  assert.deepEqual(actionTitles(null, { status: 'failed', error: 'x' }).titles, ['Повторить', 'Открыть карточку', 'Удалить из списка']);
  assert.deepEqual(actionTitles(null, { status: 'canceled' }).titles, ['Повторить', 'Открыть карточку', 'Удалить из списка']);
  assert.deepEqual(actionTitles(null, { status: 'queued' }).titles, ['Отменить', 'Открыть карточку']);
  assert.deepEqual(actionTitles(null, { status: 'downloading' }).titles, ['Отменить', 'Открыть карточку']);
  assert.deepEqual(actionTitles(null, { status: 'processing' }).titles, ['Отменить', 'Открыть карточку']);
});

test('open card is offered only with tmdb data', () => {
  const done = ['Смотреть', 'Удалить из списка', 'Удалить вместе с файлом'];
  assert.deepEqual(actionTitles(null, { status: 'done', tmdb_id: null }).titles, done);
  assert.deepEqual(actionTitles(null, { status: 'done', media_type: null }).titles, done);
});

test('open card pushes the Lampa full card', () => {
  const env = actionTitles(null, { status: 'downloading', tmdb_id: 100088, media_type: 'tv', title: 'Одни из нас', original_title: null }).env;
  env.choose('Открыть карточку');
  const calls = env.Lampa.Activity.push.calls;
  assert.deepEqual(plain(calls[calls.length - 1][0]), {
    url: '', component: 'full', id: 100088, method: 'tv', source: 'tmdb', title: 'Одни из нас',
    card: { id: 100088, source: 'tmdb', name: 'Одни из нас' },
  });
  assert.equal(env.requests.filter(function (r) { return r.method === 'DELETE'; }).length, 0);
});

test('open card of a movie carries its titles', () => {
  const env = actionTitles(null, { status: 'done', title: 'Дюна: Часть вторая', original_title: 'Dune: Part Two' }).env;
  env.choose('Открыть карточку');
  const calls = env.Lampa.Activity.push.calls;
  assert.deepEqual(plain(calls[calls.length - 1][0]), {
    url: '', component: 'full', id: 693134, method: 'movie', source: 'tmdb', title: 'Дюна: Часть вторая',
    card: { id: 693134, source: 'tmdb', title: 'Дюна: Часть вторая', original_title: 'Dune: Part Two' },
  });
});

test('a delete answered "not found" just refreshes the list', () => {
  const env = actionTitles(null, { id: 'T9', status: 'done' }).env;
  env.choose('Удалить вместе с файлом');
  env.choose('Удалить файл');
  const before = downloadRequests(env).length;
  env.requests[env.requests.length - 1].respond(404, { detail: 'Задача не найдена' });
  assert.deepEqual(env.notices(), []);
  assert.equal(downloadRequests(env).length, before + 1);
});

test('delete with file asks first and sends files=true only on yes', () => {
  const env = actionTitles(null, { id: 'T9', status: 'done' }).env;
  env.choose('Удалить вместе с файлом');
  assert.equal(env.lastSelect().title, 'Удалить файл с диска?');
  assert.deepEqual(plain(env.lastSelect().items.map(function (i) { return i.title; })), ['Удалить файл', 'Отмена']);
  env.choose('Отмена');
  assert.equal(env.requests.filter(function (r) { return r.method === 'DELETE'; }).length, 0);
  assert.equal(env.Lampa.Controller.toggle.calls.slice(-1)[0][0], 'content');

  rows(env)[0].trigger('hover:enter');
  env.choose('Удалить вместе с файлом');
  env.back();
  assert.equal(env.requests.filter(function (r) { return r.method === 'DELETE'; }).length, 0);
  assert.equal(env.Lampa.Controller.toggle.calls.slice(-1)[0][0], 'content');

  rows(env)[0].trigger('hover:enter');
  env.choose('Удалить вместе с файлом');
  env.choose('Удалить файл');
  const del = env.requests[env.requests.length - 1];
  assert.equal(del.method, 'DELETE');
  assert.equal(del.url, 'http://nas:8787/api/downloads/T9?files=true');
  const before = downloadRequests(env).length;
  del.respond(204, '');
  assert.equal(downloadRequests(env).length, before + 1);
});

test('delete with file on an unreachable server shows a notice', () => {
  const env = actionTitles(null, { id: 'T9', status: 'done' }).env;
  env.choose('Удалить вместе с файлом');
  env.choose('Удалить файл');
  env.requests[env.requests.length - 1].fail();
  assert.deepEqual(env.notices(), ['DLNA-сервер недоступен']);
});

test('a task being deleted opens no actions', () => {
  const env = openScreen();
  lastDownloadRequest(env).respond(200, [task({ status: 'deleting' })]);
  rows(env)[0].trigger('hover:enter');
  assert.equal(env.selects.length, 0);
});

test('long press opens the same actions', () => {
  const env = openScreen();
  lastDownloadRequest(env).respond(200, [task({ status: 'done' })]);
  rows(env)[0].trigger('hover:long');
  assert.deepEqual(plain(env.lastSelect().items.map(function (i) { return i.title; })),
    ['Смотреть', 'Открыть карточку', 'Удалить из списка', 'Удалить вместе с файлом']);
  assert.equal(env.lastSelect().title, 'Дюна: Часть вторая (2024)');
});

test('delete calls DELETE and refreshes', () => {
  const env = actionTitles(null, { id: 'T9', status: 'done' }).env;
  const before = downloadRequests(env).length;
  env.choose('Удалить из списка');
  const del = env.requests[env.requests.length - 1];
  assert.equal(del.method, 'DELETE');
  assert.equal(del.url, 'http://nas:8787/api/downloads/T9');
  assert.equal(downloadRequests(env).length, before);
  del.respond(204, '');
  assert.equal(downloadRequests(env).length, before + 1);
  lastDownloadRequest(env).respond(200, []);
  assert.equal(screenText(env), 'Загрузок пока нет');
  assert.equal(env.Lampa.Controller.toggle.calls.slice(-1)[0][0], 'content');
});

test('cancel calls DELETE for an active download', () => {
  const env = actionTitles(null, { id: 'T5', status: 'downloading' }).env;
  env.choose('Отменить');
  const del = env.requests[env.requests.length - 1];
  assert.equal(del.method, 'DELETE');
  assert.equal(del.url, 'http://nas:8787/api/downloads/T5');
});

test('retry posts to retry and refreshes; a refusal is shown', () => {
  const env = actionTitles(null, { id: 'T7', status: 'failed', error: EXPIRED }).env;
  env.choose('Повторить');
  const retry = env.requests[env.requests.length - 1];
  assert.equal(retry.method, 'POST');
  assert.equal(retry.url, 'http://nas:8787/api/downloads/T7/retry');
  const before = downloadRequests(env).length;
  retry.respond(202, task({ id: 'T7' }));
  assert.equal(downloadRequests(env).length, before + 1);

  lastDownloadRequest(env).respond(200, [task({ id: 'T7', status: 'failed', error: EXPIRED })]);
  rows(env)[0].trigger('hover:enter');
  env.choose('Повторить');
  env.requests[env.requests.length - 1].respond(409, { detail: 'Загрузка ещё останавливается' });
  assert.deepEqual(env.notices(), ['Загрузка ещё останавливается']);
});

test('watch plays the finished file from the library', () => {
  const env = actionTitles(null, { id: 'T3', status: 'done', tmdb_id: 693134, media_type: 'movie' }).env;
  env.choose('Смотреть');
  const lib = env.requests[env.requests.length - 1];
  assert.equal(lib.method, 'GET');
  assert.equal(lib.url, 'http://nas:8787/api/library?tmdb_id=693134&media_type=movie');
  lib.respond(200, [
    { task_id: 'OTHER', status: 'done', stream_url: 'http://nas:9118/dlna/stream?path=other' },
    { task_id: 'T3', status: 'done', stream_url: 'http://nas:9118/dlna/stream?path=dune' },
  ]);
  assert.deepEqual(plain(env.origPlay.calls), [[{
    title: 'Дюна: Часть вторая (2024)',
    url: 'http://nas:9118/dlna/stream?path=dune',
    // Without an original title, the key is the one Lampa makes for a card that has none.
    timeline: { hash: lampaHash(undefined), percent: 0, time: 0, duration: 0 },
  }]]);
  // Plays at once: the player is not wrapped by any menu.
  assert.equal(env.selects.length, 1);
});

test('watch continues from the same position as online viewing', () => {
  const env = actionTitles(null, {
    id: 'T3', status: 'done', tmdb_id: 693134, media_type: 'movie', original_title: 'Dune: Part Two',
  }).env;
  env.choose('Смотреть');
  env.requests[env.requests.length - 1].respond(200, [
    { task_id: 'T3', status: 'done', season: null, episode: null, stream_url: 'http://nas:9118/dlna/stream?path=dune' },
  ]);
  assert.equal(env.origPlay.calls[0][0].timeline.hash, lampaHash('Dune: Part Two'));
});

test('watch of an episode uses the showy episode key', () => {
  const env = actionTitles(null, {
    id: 'T4', status: 'done', tmdb_id: 100088, media_type: 'tv', season: 1, episode: 3, original_title: null,
  }).env;
  env.choose('Смотреть');
  env.requests[env.requests.length - 1].respond(200, [
    { task_id: 'T4', status: 'done', season: 1, episode: 3, stream_url: 'http://nas:9118/dlna/stream?path=e3' },
  ]);
  // Show cards have no original_title, so Lampa's key ends with an empty string.
  assert.equal(env.origPlay.calls[0][0].timeline.hash, lampaHash('13'));
});

test('watch without a playable file shows a notice', () => {
  const env = actionTitles(null, { id: 'T3', status: 'done' }).env;
  env.choose('Смотреть');
  env.requests[env.requests.length - 1].respond(200, [{ task_id: 'T3', status: 'done', stream_url: null }]);
  assert.equal(env.origPlay.calls.length, 0);
  assert.deepEqual(env.notices(), ['Файл не найден на DLNA-сервере']);
});

test('back from the actions menu returns focus to the list', () => {
  const env = actionTitles(null, { status: 'done' }).env;
  env.back();
  assert.equal(env.Lampa.Controller.toggle.calls.slice(-1)[0][0], 'content');
});

test('the screen asks the server from plugin settings', () => {
  const env = openScreen({ storage: { lnd_server: 'http://192.168.1.50:8787/' } });
  assert.equal(lastDownloadRequest(env).url, 'http://192.168.1.50:8787/api/downloads');
});

function offersDownload(env) {
  const menu = [];
  env.window.lampac_online_context_menu.push(menu, { file: 'https://cdn.example/a.m3u8' }, { element: { title: 'x' } });
  return menu.length === 1;
}

test('missing interface APIs do not break the long-press item', () => {
  const env = load({ noUi: true, appready: true, storage: { lnd_menu_enabled: true } });
  assert.equal(offersDownload(env), true);
});

test('a broken menu does not break the long-press item', () => {
  const env = load({ appready: true, window: { $: function () { throw new Error('no dom'); } } });
  assert.equal(offersDownload(env), true);
});

function headClasses(env) {
  return env.headActions.children.map(function (c) { return c.classes.join(' '); });
}

test('a header button opens the downloads screen, right after search', () => {
  const env = load({ appready: true });
  assert.deepEqual(headClasses(env), [
    'head__action selector open--search',
    'head__action selector lnd-head-button',
    'head__action selector full--screen',
  ]);
  const button = env.headActions.children[1];
  assert.match(button.html(), /<svg/);
  button.trigger('hover:enter');
  assert.deepEqual(plain(env.Lampa.Activity.push.calls[0][0]), { component: 'lnd_downloads', title: 'Загрузки', url: '' });
});

test('without a search icon the header button goes first', () => {
  const env = load({ appready: true, noSearchIcon: true });
  assert.deepEqual(headClasses(env), ['head__action selector lnd-head-button', 'head__action selector full--screen']);
});

test('the header button is added once, when the app is ready', () => {
  const env = load();
  assert.equal(env.headActions.children.length, 2);
  env.sendApp('ready');
  env.reload();
  env.sendApp('ready');
  assert.equal(env.headActions.children.filter(function (c) { return c.hasClass('lnd-head-button'); }).length, 1);
});

test('a total below a gigabyte is shown in megabytes', () => {
  const env = openScreen();
  lastDownloadRequest(env).respond(200, [
    task({ status: 'downloading', display_name: 'X', progress: 50, downloaded_bytes: 262144000, total_bytes: 524288000 }),
  ]);
  assert.deepEqual(rowTexts(env), ['X · Загружается · 50% · 250 МБ / 500 МБ']);
});
