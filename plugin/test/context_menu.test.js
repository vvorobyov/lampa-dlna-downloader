'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { load } = require('./lampa_stub');

const MOVIE = {
  id: 693134,
  title: 'Дюна: Часть вторая',
  original_title: 'Dune: Part Two',
  release_date: '2024-02-27',
  backdrop_path: '/back.jpg',
};

const SHOW = {
  id: 1399,
  name: 'Игра престолов',
  original_name: 'Game of Thrones',
  first_air_date: '2011-04-17',
  number_of_seasons: 8,
  backdrop_path: '/got.jpg',
};

const TEXT_DOWNLOAD = 'Скачать в DLNA';

// What a Lampac online source (showy) resolves for a series episode row on long press.
function episodeFile() {
  return {
    file: 'https://cdn.example/1080.m3u8 or https://cdn2.example/1080.m3u8',
    quality: {
      '1080p': 'https://cdn.example/1080.m3u8 or https://cdn2.example/1080.m3u8',
      '720p': 'https://cdn.example/720.m3u8',
    },
  };
}

function episodeRow() {
  return { title: 'Серия 2', season: 1, episode: 2, voice_name: 'LostFilm' };
}

function movieFile() {
  return { file: 'https://cdn.example/movie.mp4' };
}

function movieRow() {
  return { title: 'Дюна' };
}

// Does what the online source does on long press: builds its menu, lets the hook add items,
// and on a choice calls the hook's onSelect with the chosen item.
function longPress(L, extra, row) {
  const menu = [{ title: 'Запустить плеер - Lampa', player: 'lampa' }];
  const params = { element: row === undefined ? movieRow() : row };
  L.window.lampac_online_context_menu.push(menu, extra, params);
  return {
    titles: menu.map((i) => i.title),
    choose(title) {
      const item = menu.filter((i) => i.title === title)[0];
      if (!item) throw new Error('no menu item ' + title);
      L.window.lampac_online_context_menu.onSelect(item, params);
    },
  };
}

function download(L, extra, row) {
  const menu = longPress(L, extra, row);
  menu.choose(TEXT_DOWNLOAD);
  return menu;
}

function body(L) {
  assert.equal(L.requests.length, 1, 'exactly one request is sent');
  return L.requests[0].json;
}

test('a normal click plays as usual: the player is not wrapped', () => {
  const L = load({ activity: { movie: MOVIE } });
  assert.equal(L.Lampa.Player.play, L.origPlay);
  assert.equal(L.Lampa.Player.playlist, L.origPlaylist);
  assert.equal(L.Lampa.Player.subtitles, L.origSubtitles);
});

test('long press menu gets the download item after the source items', () => {
  const L = load({ activity: { movie: MOVIE } });
  assert.deepEqual(longPress(L, movieFile()).titles, ['Запустить плеер - Lampa', TEXT_DOWNLOAD]);
  assert.equal(L.requests.length, 0);
  assert.equal(L.selects.length, 0);
});

test('no download item when the setting is off', () => {
  [false, 'false'].forEach((value) => {
    const L = load({ storage: { lnd_menu_enabled: value } });
    assert.deepEqual(longPress(L, movieFile()).titles, ['Запустить плеер - Lampa']);
  });
});

test('no download item for local, non-http or missing files', () => {
  const files = [
    'http://192.168.1.10:9118/dlna/stream?path=a.mp4',
    'http://localhost:8080/x.mp4',
    'http://127.0.0.1/x.mp4',
    'http://10.0.0.5/x.mp4',
    'http://172.16.0.1/x.mp4',
    'http://169.254.1.1/x.mp4',
    'http://[::1]:8080/x.mp4',
    'http://nas.local/x.mp4',
    'http://nas:9118/dlna/stream?path=a.mp4',
    'http://user@192.168.1.10/x.mp4',
    'magnet:?xt=urn:btih:abc',
    '',
  ];
  files.forEach((file) => {
    const L = load();
    assert.deepEqual(longPress(L, { file: file }).titles, ['Запустить плеер - Lampa'], file);
  });
  [undefined, null, 'x', { quality: {} }].forEach((extra) => {
    const L = load();
    assert.deepEqual(longPress(L, extra).titles, ['Запустить плеер - Lampa'], String(extra));
  });
});

test('public addresses that only look private still get the item', () => {
  ['https://172.32.0.1/x.m3u8', 'https://10.cdn.example/x.m3u8', 'https://example.localhost.cdn/x'].forEach((file) => {
    const L = load();
    assert.deepEqual(longPress(L, { file: file }).titles, ['Запустить плеер - Lampa', TEXT_DOWNLOAD], file);
  });
});

test('download posts the episode payload and does not start the player', () => {
  const seasonData = { season_number: 1, episodes: [{ episode_number: 1 }, { episode_number: 2 }] };
  const L = load({
    token: 'secret',
    activity: { component: 'showy_lampac', movie: SHOW },
    seasons: { 1: seasonData },
    xhr: { status: 202, body: { id: 't1' } },
  });
  const extra = episodeFile();
  download(L, extra, episodeRow());

  assert.equal(L.origPlay.calls.length, 0);

  const seasonsCall = L.Lampa.Api.sources.tmdb.seasons.calls[0];
  assert.equal(seasonsCall[0], SHOW);
  assert.deepEqual(Array.from(seasonsCall[1]), [1]);

  const req = L.requests[0];
  assert.equal(req.method, 'POST');
  assert.equal(req.url, 'http://nas:8787/api/downloads');
  assert.equal(req.async, true);
  assert.equal(req.timeout, 5000);
  assert.equal(req.requestHeaders['Content-Type'], 'application/json');
  assert.equal(req.requestHeaders['X-Api-Token'], 'secret');

  const b = body(L);
  assert.equal(b.url, 'https://cdn.example/1080.m3u8');
  assert.equal(b.url_reserve, 'https://cdn2.example/1080.m3u8');
  assert.deepEqual(b.qualities, extra.quality);
  assert.equal(b.selected_quality, '1080p');
  assert.equal(b.media_type, 'tv');
  assert.equal(b.title, 'Игра престолов');
  assert.equal(b.original_title, 'Game of Thrones');
  assert.equal(b.year, 2011);
  assert.equal(b.tmdb_id, 1399);
  assert.equal(b.season, 1);
  assert.equal(b.episode, 2);
  assert.equal(b.voice_name, 'LostFilm');
  assert.equal(b.file_title, 'Серия 2');
  assert.equal(b.headers, null);
  assert.deepEqual(b.card, SHOW);
  assert.deepEqual(b.season_data, seasonData);
  assert.equal(b.thumb_url, 'https://image.tmdb.org/t/p/w400/got.jpg');

  assert.deepEqual(L.notices(), ['Отправлено в DLNA']);
});

test('movie payload uses the card of the online screen', () => {
  const L = load({ activity: { component: 'showy_lampac', movie: MOVIE }, xhr: { status: 202, body: {} } });
  download(L, { file: 'https://cdn.example/movie.mp4', quality: { '1080p': 'https://cdn.example/other.mp4', bad: 42 } });
  const b = body(L);
  assert.equal(b.url, 'https://cdn.example/movie.mp4');
  assert.equal(b.url_reserve, null);
  assert.equal(b.media_type, 'movie');
  assert.equal(b.title, 'Дюна: Часть вторая');
  assert.equal(b.original_title, 'Dune: Part Two');
  assert.equal(b.year, 2024);
  assert.equal(b.tmdb_id, 693134);
  assert.deepEqual(b.qualities, { '1080p': 'https://cdn.example/other.mp4' });
  assert.equal(b.selected_quality, null);
  assert.equal(b.season, null);
  assert.equal(b.episode, null);
  assert.equal(b.season_data, null);
  assert.equal(b.thumb_url, 'https://image.tmdb.org/t/p/w400/back.jpg');
  assert.equal(L.Lampa.Api.sources.tmdb.seasons.calls.length, 0);
});

test('without a card the row title is sent and nothing breaks', () => {
  const L = load({ activity: null, xhr: { status: 202, body: {} } });
  download(L, movieFile());
  const b = body(L);
  assert.equal(b.title, 'Дюна');
  assert.equal(b.media_type, 'movie');
  assert.equal(b.card, null);
  assert.equal(b.tmdb_id, null);
  assert.equal(b.thumb_url, null);
  assert.equal(b.qualities, null);
});

test('no title means no request and a notice', () => {
  const L = load({ activity: null, xhr: { status: 202, body: {} } });
  download(L, movieFile(), null);
  assert.equal(L.requests.length, 0);
  assert.deepEqual(L.notices(), ['Не удалось определить название фильма']);
});

test('season data is awaited at most 3 seconds', () => {
  const L = load({ activity: { movie: SHOW }, seasons: 'never', xhr: { status: 202, body: {} } });
  download(L, episodeFile(), episodeRow());
  assert.equal(L.requests.length, 0, 'waits for the season data first');
  const timer = L.timers.filter((t) => !t.cleared)[0];
  assert.equal(timer.ms, 3000);
  L.runTimers();
  const b = body(L);
  assert.equal(b.season_data, null);
  assert.equal(b.season, 1);
});

test('season data that comes after the wait does not send twice', () => {
  const L = load({ activity: { movie: SHOW }, seasons: 'manual', xhr: { status: 202, body: {} } });
  download(L, episodeFile(), episodeRow());
  L.runTimers();
  L.seasonCallbacks[0]({ 1: { episodes: [] } });
  assert.equal(L.requests.length, 1);
  assert.equal(L.requests[0].json.season_data, null);
});

test('season data that comes in time cancels the wait', () => {
  const L = load({ activity: { movie: SHOW }, seasons: 'manual', xhr: { status: 202, body: {} } });
  download(L, episodeFile(), episodeRow());
  L.seasonCallbacks[0]({ 1: { episodes: [{ episode_number: 2 }] } });
  L.runTimers();
  assert.equal(L.requests.length, 1);
  assert.deepEqual(L.requests[0].json.season_data, { episodes: [{ episode_number: 2 }] });
});

test('server answers are shown as notifications', () => {
  const cases = [
    [{ status: 202, body: { id: 'a' } }, 'Отправлено в DLNA'],
    [{ status: 200, body: { id: 'a' } }, 'Уже качается в DLNA'],
    [{ status: 409, body: { detail: 'Задача уже завершена' } }, 'Задача уже завершена'],
    [{ status: 422, body: { detail: 'Неверная ссылка' } }, 'Неверная ссылка'],
    [{ status: 401, body: { detail: 'Unauthorized' } }, 'Неверный токен API — переустановите плагин или проверьте API_TOKEN на сервере'],
    ['down', 'DLNA-сервер недоступен'],
    ['timeout', 'DLNA-сервер недоступен'],
  ];
  cases.forEach(([xhr, text]) => {
    const L = load({ activity: { movie: MOVIE }, xhr: xhr });
    download(L, movieFile());
    assert.deepEqual(L.notices(), [text], JSON.stringify(xhr));
  });
});

test('unexpected server error is still reported', () => {
  const L = load({ activity: { movie: MOVIE }, xhr: { status: 500, body: 'oops' } });
  download(L, movieFile());
  assert.equal(L.notices().length, 1);
  assert.match(L.notices()[0], /500/);
});

test('no token means no token header', () => {
  const L = load({ activity: { movie: MOVIE }, xhr: { status: 202, body: {} } });
  download(L, movieFile());
  assert.equal('X-Api-Token' in L.requests[0].requestHeaders, false);
});

test('server address from plugin settings is used', () => {
  const L = load({
    activity: { movie: MOVIE },
    storage: { lnd_server: 'http://192.168.1.10:8787/' },
    xhr: { status: 202, body: {} },
  });
  download(L, movieFile());
  assert.equal(L.requests[0].url, 'http://192.168.1.10:8787/api/downloads');
});

test('choosing another item of the source menu sends nothing', () => {
  const L = load({ activity: { movie: MOVIE }, xhr: { status: 202, body: {} } });
  longPress(L, movieFile()).choose('Запустить плеер - Lampa');
  assert.equal(L.requests.length, 0);
});

test('broken Lampa.Activity does not block downloading', () => {
  const L = load({ xhr: { status: 202, body: {} } });
  L.Lampa.Activity.active = function () { throw new Error('no activity'); };
  download(L, movieFile());
  assert.equal(body(L).title, 'Дюна');
});

test('a hook another plugin set before keeps working', () => {
  const pushed = [];
  const selected = [];
  const other = {
    push: function (menu) { pushed.push(true); menu.push({ title: 'Другой плагин', other: true }); },
    onSelect: function (item) { selected.push(item.title); },
  };
  const L = load({ activity: { movie: MOVIE }, window: { lampac_online_context_menu: other }, xhr: { status: 202, body: {} } });
  const menu = longPress(L, movieFile());
  assert.deepEqual(menu.titles, ['Запустить плеер - Lampa', 'Другой плагин', TEXT_DOWNLOAD]);
  menu.choose('Другой плагин');
  assert.deepEqual(selected, ['Другой плагин']);
  assert.equal(L.requests.length, 0);
  menu.choose(TEXT_DOWNLOAD);
  assert.deepEqual(selected, ['Другой плагин', TEXT_DOWNLOAD]);
  assert.equal(L.requests.length, 1);
});

test('a broken hook of another plugin does not hide the download item', () => {
  const other = {
    push: function () { throw new Error('broken'); },
    onSelect: function () { throw new Error('broken'); },
  };
  const L = load({ activity: { movie: MOVIE }, window: { lampac_online_context_menu: other }, xhr: { status: 202, body: {} } });
  const menu = longPress(L, movieFile());
  assert.deepEqual(menu.titles, ['Запустить плеер - Lampa', TEXT_DOWNLOAD]);
  menu.choose(TEXT_DOWNLOAD);
  assert.equal(L.requests.length, 1);
});

test('double load does not add the item twice', () => {
  const L = load({ activity: { movie: MOVIE } });
  L.reload();
  assert.deepEqual(longPress(L, movieFile()).titles, ['Запустить плеер - Lampa', TEXT_DOWNLOAD]);
  assert.equal(L.Lampa.Utils.putScriptAsync.calls.length, 1);
});

test('loads dlna.js once from lampac', () => {
  const L = load({ lampac: 'http://nas:9118' });
  const calls = L.Lampa.Utils.putScriptAsync.calls;
  assert.equal(calls.length, 1);
  assert.deepEqual(Array.from(calls[0][0]), ['http://nas:9118/dlna.js']);
  assert.equal(typeof calls[0][1], 'function');
});

test('dlna.js is not loaded when the DLNA plugin is already there', () => {
  const L = load({ window: { plugin_lampac_dlna: true } });
  assert.equal(L.Lampa.Utils.putScriptAsync.calls.length, 0);
});

test('dlna.js is not loaded without a lampac address', () => {
  const L = load({ lampac: '' });
  assert.equal(L.Lampa.Utils.putScriptAsync.calls.length, 0);
});
