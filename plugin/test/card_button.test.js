'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { load, lampaHash } = require('./lampa_stub');

// Values made inside the plugin's vm context have that context's prototypes.
function plain(value) {
  return JSON.parse(JSON.stringify(value));
}

const MOVIE = {
  id: 693134,
  title: 'Дюна: Часть вторая',
  original_title: 'Dune: Part Two',
  release_date: '2024-02-27',
};

// Lampa's full card copies a show's original_name into original_title before the 'full'
// event, so a show card has both.
const SHOW = {
  id: 100088,
  name: 'Одни из нас',
  original_name: 'The Last of Us',
  original_title: 'The Last of Us',
  first_air_date: '2023-01-15',
  number_of_seasons: 2,
};

const STREAM = 'http://nas:9118/dlna/stream?path=';

function entry(fields) {
  return Object.assign({
    task_id: 'T1',
    status: 'done',
    progress: 100,
    season: null,
    episode: null,
    voice_name: null,
    relative_path: 'Фильмы/Дюна Часть вторая (2024)/Дюна Часть вторая (2024).mp4',
    stream_url: STREAM + 'movie.mp4',
  }, fields);
}

function downloading(fields) {
  return entry(Object.assign({ status: 'downloading', progress: 42.7, relative_path: null, stream_url: null }, fields));
}

function library(body) {
  return { appready: true, xhr: { status: 200, body: body } };
}

function nasButtons(screen) {
  return screen.findAll('lnd-card-button');
}

function nasButton(screen) {
  const buttons = nasButtons(screen);
  assert.equal(buttons.length, 1);
  return buttons[0];
}

function hashInputs(env) {
  return env.Lampa.Utils.hash.calls.map(function (c) { return c[0]; });
}

function rowTitles(env) {
  return plain(env.lastSelect().items.map(function (i) { return i.title; }));
}

test('no button when server down', () => {
  const env = load({ appready: true, xhr: 'down' });
  const screen = env.openCard(MOVIE);
  assert.equal(env.requests.length, 1);
  assert.equal(nasButtons(screen).length, 0);
  assert.deepEqual(env.notices(), []);
});

test('no button on timeout, empty library or a broken answer', () => {
  [{ xhr: 'timeout' }, library([]), library({ detail: 'x' }), { xhr: { status: 500, body: 'oops' } }].forEach(function (options) {
    const env = load(Object.assign({ appready: true }, options));
    const screen = env.openCard(MOVIE);
    assert.equal(nasButtons(screen).length, 0);
    assert.deepEqual(env.notices(), []);
  });
});

test('library request uses the card id, media type and the short timeout', () => {
  const env = load({ appready: true });
  env.openCard(MOVIE);
  env.openCard(SHOW);
  assert.equal(env.requests[0].method, 'GET');
  assert.equal(env.requests[0].url, 'http://nas:8787/api/library?tmdb_id=693134&media_type=movie');
  assert.equal(env.requests[0].timeout, 5000);
  assert.equal(env.requests[1].url, 'http://nas:8787/api/library?tmdb_id=100088&media_type=tv');
});

test('only the complite event of the card screen adds the button', () => {
  const env = load(library([entry()]));
  const screen = env.openCard(MOVIE, 'start');
  env.openCard(MOVIE, 'build', screen);
  assert.equal(env.requests.length, 0);
  assert.equal(nasButtons(screen).length, 0);
});

test('downloading movie shows percent and notifies instead of playing', () => {
  const env = load(library([downloading()]));
  const screen = env.openCard(MOVIE);
  const button = nasButton(screen);
  assert.ok(button.hasClass('full-start__button'));
  assert.ok(button.hasClass('selector'));
  assert.equal(button.text(), 'DLNA · 42%');

  button.trigger('hover:enter');
  assert.deepEqual(env.notices(), ['Ещё качается: 42%']);
  assert.equal(env.origPlay.calls.length, 0);
  assert.equal(env.selects.length, 0);
});

test('label shows the largest progress when several files are downloading', () => {
  const env = load(library([downloading({ progress: 10 }), downloading({ task_id: 'T2', progress: 63.2 })]));
  const button = nasButton(env.openCard(MOVIE));
  assert.equal(button.text(), 'DLNA · 63%');
  button.trigger('hover:enter');
  assert.deepEqual(env.notices(), ['Ещё качается: 63%']);
});

test('movie button label готово and plays stream_url with showy timeline hash', () => {
  const env = load(library([entry(), downloading({ task_id: 'T2', voice_name: 'Дубляж' })]));
  const screen = env.openCard(MOVIE);
  const button = nasButton(screen);
  assert.equal(button.text(), 'DLNA · готово');
  // Next to the card's own play button.
  const row = screen.findAll('full-start-new__buttons')[0];
  assert.equal(row.children.indexOf(button), row.children.indexOf(screen.findAll('button--play')[0]) + 1);

  button.trigger('hover:enter');
  assert.ok(hashInputs(env).indexOf('Dune: Part Two') !== -1);
  assert.equal(env.origPlay.calls.length, 1);
  const data = plain(env.origPlay.calls[0][0]);
  assert.deepEqual(data, {
    title: 'Дюна: Часть вторая',
    url: STREAM + 'movie.mp4',
    timeline: { hash: lampaHash('Dune: Part Two'), percent: 0, time: 0, duration: 0 },
  });
  assert.deepEqual(plain(env.Lampa.Timeline.view.calls[0]), [lampaHash('Dune: Part Two')]);
  assert.equal(env.selects.length, 0);
});

test('movie with several finished voices asks which one to play', () => {
  const env = load({ appready: true, xhr: { status: 200, body: [
    entry({ voice_name: 'Дубляж', stream_url: STREAM + 'a.mp4' }),
    entry({ task_id: 'T2', voice_name: 'LostFilm', stream_url: STREAM + 'b.mp4' }),
  ] }, controller: 'full_start' });
  const button = nasButton(env.openCard(MOVIE));
  button.trigger('hover:enter');
  assert.equal(env.origPlay.calls.length, 0);
  assert.deepEqual(rowTitles(env), ['Дубляж · готово', 'LostFilm · готово']);

  env.Lampa.Controller.toggle('select');
  env.choose('LostFilm · готово');
  assert.equal(env.origPlay.calls.length, 1);
  assert.equal(env.origPlay.calls[0][0].url, STREAM + 'b.mp4');
  assert.equal(env.origPlay.calls[0][0].timeline.hash, lampaHash('Dune: Part Two'));
  // Focus went back to the card before the player started.
  assert.equal(env.Lampa.Controller.toggle.calls[env.Lampa.Controller.toggle.calls.length - 1][0], 'full_start');
});

test('closing the voice choice gives focus back to the card', () => {
  const env = load({ appready: true, xhr: { status: 200, body: [
    entry({ voice_name: 'Дубляж' }), entry({ task_id: 'T2', voice_name: 'LostFilm' }),
  ] }, controller: 'full_start' });
  nasButton(env.openCard(MOVIE)).trigger('hover:enter');
  env.Lampa.Controller.toggle('select');
  env.back();
  assert.equal(env.Lampa.Controller.toggle.calls[env.Lampa.Controller.toggle.calls.length - 1][0], 'full_start');
  assert.equal(env.origPlay.calls.length, 0);
});

test('series select lists episodes and sets playlist', () => {
  const env = load({ appready: true, controller: 'full_start', xhr: { status: 200, body: [
    entry({ task_id: 'A', season: 1, episode: 2, voice_name: 'LostFilm', stream_url: STREAM + 'a.mp4' }),
    downloading({ task_id: 'B', season: 1, episode: 3 }),
    entry({ task_id: 'C', season: 11, episode: 3, voice_name: '', stream_url: STREAM + 'c.mp4' }),
  ] } });
  const button = nasButton(env.openCard(SHOW));
  assert.equal(button.text(), 'DLNA · готово');

  button.trigger('hover:enter');
  assert.equal(env.origPlay.calls.length, 0);
  assert.equal(env.lastSelect().title, 'Одни из нас');
  assert.deepEqual(rowTitles(env), ['S01E02 · LostFilm · готово', 'S01E03 · 42%', 'S11E03 · готово']);

  env.Lampa.Controller.toggle('select');
  env.choose('S11E03 · готово');
  // Same key as showy: season, ':' after season 10, episode, then the card's original_title.
  assert.ok(hashInputs(env).indexOf('11:3The Last of Us') !== -1);
  assert.ok(hashInputs(env).indexOf('12The Last of Us') !== -1);
  assert.equal(env.origPlay.calls.length, 1);
  assert.deepEqual(plain(env.origPlay.calls[0][0]), {
    title: 'Одни из нас S11E03',
    url: STREAM + 'c.mp4',
    timeline: { hash: lampaHash('11:3The Last of Us'), percent: 0, time: 0, duration: 0 },
  });
  assert.equal(env.origPlaylist.calls.length, 1);
  assert.deepEqual(plain(env.origPlaylist.calls[0][0]), [
    {
      title: 'Одни из нас S01E02',
      url: STREAM + 'a.mp4',
      timeline: { hash: lampaHash('12The Last of Us'), percent: 0, time: 0, duration: 0 },
    },
    {
      title: 'Одни из нас S11E03',
      url: STREAM + 'c.mp4',
      timeline: { hash: lampaHash('11:3The Last of Us'), percent: 0, time: 0, duration: 0 },
    },
  ]);
  assert.equal(env.Lampa.Controller.toggle.calls[env.Lampa.Controller.toggle.calls.length - 1][0], 'full_start');
});

test('series key without original_title is just season and episode, as showy does', () => {
  const card = Object.assign({}, SHOW);
  delete card.original_title;
  const env = load(library([entry({ season: 1, episode: 2 })]));
  nasButton(env.openCard(card)).trigger('hover:enter');
  env.choose('S01E02 · готово');
  assert.equal(env.origPlay.calls[0][0].timeline.hash, lampaHash('12'));
});

test('choosing a downloading episode notifies and does not play', () => {
  const env = load({ appready: true, controller: 'full_start', xhr: { status: 200, body: [
    downloading({ season: 1, episode: 3, progress: 42.7 }),
  ] } });
  const button = nasButton(env.openCard(SHOW));
  assert.equal(button.text(), 'DLNA · 42%');
  button.trigger('hover:enter');
  assert.deepEqual(rowTitles(env), ['S01E03 · 42%']);
  env.Lampa.Controller.toggle('select');
  env.choose('S01E03 · 42%');
  assert.deepEqual(env.notices(), ['Ещё качается: 42%']);
  assert.equal(env.origPlay.calls.length, 0);
  assert.equal(env.Lampa.Controller.toggle.calls[env.Lampa.Controller.toggle.calls.length - 1][0], 'full_start');
});

test('library playback starts at once', () => {
  const env = load(library([entry({ stream_url: 'http://192.168.1.5:9118/dlna/stream?path=x.mp4' })]));
  nasButton(env.openCard(MOVIE)).trigger('hover:enter');
  assert.equal(env.selects.length, 0);
  assert.equal(env.origPlay.calls.length, 1);
  assert.equal(env.origPlay.calls[0][0].url, 'http://192.168.1.5:9118/dlna/stream?path=x.mp4');
});

test('a late answer for a closed card adds nothing', () => {
  const env = load({ appready: true, controller: 'full_start' });
  const screen = env.openCard(MOVIE);
  screen.remove();
  env.requests[0].respond(200, [entry()]);
  assert.equal(nasButtons(screen).length, 0);
  assert.equal(env.Lampa.Controller.collectionAppend.calls.length, 0);
});

test('the event firing twice for one card adds a single button', () => {
  const env = load(library([entry()]));
  const screen = env.openCard(MOVIE);
  env.openCard(MOVIE, 'complite', screen);
  assert.equal(nasButtons(screen).length, 1);
});

test('the new button joins the remote navigation of the open card', () => {
  const env = load(Object.assign(library([entry()]), { controller: 'full_start' }));
  const screen = env.openCard(MOVIE);
  assert.equal(env.Lampa.Controller.collectionAppend.calls.length, 1);
  assert.equal(env.Lampa.Controller.collectionAppend.calls[0][0], nasButton(screen));
});

test('a card without an id or without a button row gets no button and no error', () => {
  const env = load(library([entry()]));
  env.openCard({ title: 'x' });
  assert.equal(env.requests.length, 0);
  const { FakeElement } = require('./lampa_stub');
  const bare = new FakeElement('div');
  env.openCard(MOVIE, 'complite', bare);
  assert.equal(bare.children.length, 0);
});

test('a broken event does not throw', () => {
  const env = load(library([entry()]));
  assert.doesNotThrow(function () {
    env.Lampa.Listener.follow.calls.filter(function (c) { return c[0] === 'full'; }).forEach(function (c) {
      c[1](null);
      c[1]({ type: 'complite' });
      c[1]({ type: 'complite', object: {}, data: { movie: MOVIE } });
    });
  });
});
