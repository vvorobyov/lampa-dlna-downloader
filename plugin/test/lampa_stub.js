'use strict';

// A minimal fake of the Lampa globals the plugin touches. The plugin source runs in a
// fresh vm context, exactly as Lampa would load it, with the server placeholders filled in
// the same way the NAS service fills them.

const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const SOURCE_PATH = path.join(__dirname, '..', 'plugin.js');

function spy(impl) {
  const fn = function () {
    const args = Array.prototype.slice.call(arguments);
    fn.calls.push(args);
    return impl ? impl.apply(this, args) : undefined;
  };
  fn.calls = [];
  return fn;
}

// A tiny stand-in for the part of jQuery the plugin uses: elements built from '<tag>' strings,
// classes, text, children and event handlers. $(selector) returns elements registered by the stub.
function FakeElement(tag) {
  this.tag = tag;
  this.classes = [];
  this.children = [];
  this.parent = null;
  this.textValue = '';
  this.htmlValue = '';
  this.attrs = {};
  this.handlers = {};
  this.length = 1;
}
FakeElement.prototype.addClass = function (names) {
  const self = this;
  String(names).split(/\s+/).filter(Boolean).forEach(function (name) {
    if (self.classes.indexOf(name) === -1) self.classes.push(name);
  });
  return this;
};
FakeElement.prototype.removeClass = function (name) {
  this.classes = this.classes.filter(function (c) { return c !== name; });
  return this;
};
FakeElement.prototype.hasClass = function (name) {
  return this.classes.indexOf(name) !== -1;
};
FakeElement.prototype.text = function (value) {
  if (value === undefined) {
    return this.textValue + this.children.map(function (c) { return c.text(); }).join('');
  }
  this.textValue = String(value);
  this.children = [];
  return this;
};
FakeElement.prototype.html = function (value) {
  if (value === undefined) return this.htmlValue;
  this.htmlValue = String(value);
  return this;
};
FakeElement.prototype.attr = function (name, value) {
  if (value === undefined) return this.attrs[name];
  this.attrs[name] = value;
  return this;
};
FakeElement.prototype.append = function (child) {
  if (child.parent) child.parent.children.splice(child.parent.children.indexOf(child), 1);
  child.parent = this;
  this.children.push(child);
  return this;
};
FakeElement.prototype.prepend = function (child) {
  if (child.parent) child.parent.children.splice(child.parent.children.indexOf(child), 1);
  child.parent = this;
  this.children.unshift(child);
  return this;
};
FakeElement.prototype.empty = function () {
  this.children.forEach(function (c) { c.parent = null; });
  this.children = [];
  this.textValue = '';
  return this;
};
FakeElement.prototype.remove = function () {
  if (this.parent) this.parent.children.splice(this.parent.children.indexOf(this), 1);
  this.parent = null;
  return this;
};
FakeElement.prototype.on = function (events, handler) {
  const self = this;
  String(events).split(/\s+/).forEach(function (name) {
    (self.handlers[name] = self.handlers[name] || []).push(handler);
  });
  return this;
};
FakeElement.prototype.trigger = function (name) {
  const self = this;
  (this.handlers[name] || []).forEach(function (h) { h.call(self, { type: name, target: self }); });
  return this;
};
FakeElement.prototype.eq = function () {
  return this;
};
// Every descendant (depth first) that has the class.
FakeElement.prototype.findAll = function (name) {
  let found = [];
  this.children.forEach(function (c) {
    if (c.hasClass(name)) found.push(c);
    found = found.concat(c.findAll(name));
  });
  return found;
};

// Inserts the element right after this one, in the same parent.
FakeElement.prototype.after = function (child) {
  if (!this.parent) return this;
  if (child.parent) child.parent.children.splice(child.parent.children.indexOf(child), 1);
  child.parent = this.parent;
  this.parent.children.splice(this.parent.children.indexOf(this) + 1, 0, child);
  return this;
};
// jQuery-like closest for a tag name ('body'): this element or its nearest ancestor.
FakeElement.prototype.closest = function (tag) {
  let element = this;
  while (element && element.tag !== tag) element = element.parent;
  return new FakeList(element ? [element] : []);
};
// jQuery-like find for class selectors, comma lists allowed: '.a, .b'.
FakeElement.prototype.find = function (selector) {
  const names = String(selector).split(',').map(function (part) {
    const match = /^\s*\.([\w-]+)\s*$/.exec(part);
    if (!match) throw new Error('fake find does not support ' + selector);
    return match[1];
  });
  const found = [];
  (function walk(element) {
    element.children.forEach(function (c) {
      if (names.some(function (n) { return c.hasClass(n); })) found.push(c);
      walk(c);
    });
  })(this);
  return new FakeList(found);
};

// The result of find(): a jQuery-like list that runs element methods on its first element.
function FakeList(items) {
  this.items = items;
  this.length = items.length;
}
FakeList.prototype.eq = function (index) {
  return new FakeList(this.items[index] ? [this.items[index]] : []);
};
FakeList.prototype.first = function () {
  return this.eq(0);
};
FakeList.prototype.find = function (selector) {
  let found = [];
  this.items.forEach(function (item) { found = found.concat(item.find(selector).items); });
  return new FakeList(found);
};
['append', 'after', 'addClass', 'text', 'on', 'trigger'].forEach(function (name) {
  FakeList.prototype[name] = function () {
    if (!this.items.length) return this;
    const result = FakeElement.prototype[name].apply(this.items[0], arguments);
    return result === this.items[0] ? this : result;
  };
});

// The part of Lampa's full card screen the plugin touches: the visible row of buttons
// with the play button in it.
function fakeCardRender() {
  const root = new FakeElement('div');
  const buttons = new FakeElement('div').addClass('full-start-new__buttons');
  buttons.append(new FakeElement('div').addClass('full-start__button selector button--play'));
  buttons.append(new FakeElement('div').addClass('full-start__button selector button--options'));
  root.append(buttons);
  return root;
}

// Lampa.Utils.hash: the 32-bit string hash Lampa keys watch positions with.
function lampaHash(input) {
  const str = (input || '') + '';
  let hash = 0;
  if (str.length === 0) return hash;
  for (let i = 0; i < str.length; i++) {
    hash = ((hash << 5) - hash) + str.charCodeAt(i);
    hash = hash & hash;
  }
  return Math.abs(hash) + '';
}

function fakeJQuery(selectors) {
  return function (value) {
    if (value instanceof FakeElement) return value;
    const match = /^<([a-z0-9]+)\s*\/?>$/i.exec(String(value));
    if (match) return new FakeElement(match[1].toLowerCase());
    if (Object.prototype.hasOwnProperty.call(selectors, value)) return selectors[value];
    throw new Error('fake $ does not support ' + value);
  };
}

function render(source, server, token, lampac) {
  return source
    .replace('"__LND_SERVER__"', JSON.stringify(server))
    .replace('"__LND_TOKEN__"', JSON.stringify(token))
    .replace('"__LND_LAMPAC__"', JSON.stringify(lampac));
}

/**
 * Loads plugin.js against a fake Lampa.
 *
 * Options:
 *   server, token, lampac  values substituted for the placeholders
 *   storage                values returned by Lampa.Storage.get
 *   activity               what Lampa.Activity.active() returns
 *   controller             name returned by Lampa.Controller.enabled()
 *   xhr                    'manual' (default: respond later via request.respond),
 *                          'down', 'timeout', or {status, body} to answer at once
 *   seasons                'manual' (default), 'never', or an object passed to the callback at once
 *   selectThrows           Lampa.Select.show throws
 *   window                 extra globals set before the plugin runs
 *   appready               window.appready is already true when the plugin runs
 *   noUi                   leave out $, Component, SettingsApi and Listener
 *   noSearchIcon           the header has no search icon
 *   lang                   Lampa's interface language; adds a Lampa.Lang that behaves like Lampa's
 */
function load(options) {
  const o = Object.assign({
    server: 'http://nas:8787',
    token: '',
    lampac: 'http://nas:9118',
    storage: {},
    activity: null,
    controller: 'content',
    xhr: 'manual',
    seasons: 'manual',
    selectThrows: false,
    window: {},
    appready: false,
    noUi: false,
    noSearchIcon: false,
    lang: null,
  }, options || {});

  const requests = [];
  const selects = [];
  const seasonCallbacks = [];
  const timers = [];
  const intervals = [];
  const appListeners = [];
  const screens = [];
  const menuList = new FakeElement('ul');
  // Lampa's header icons: fullscreen, and search unless the test leaves it out.
  const headActions = new FakeElement('div').addClass('head__actions');
  const searchIcon = new FakeElement('div').addClass('head__action selector open--search');
  if (!o.noSearchIcon) headActions.append(searchIcon);
  headActions.append(new FakeElement('div').addClass('head__action selector full--screen'));
  const documentBody = new FakeElement('body');

  function FakeXHR() {
    this.requestHeaders = {};
    this.status = 0;
    this.responseText = '';
    this.timeout = 0;
    this.onload = null;
    this.onerror = null;
    this.ontimeout = null;
    requests.push(this);
  }
  FakeXHR.prototype.open = function (method, url, async) {
    this.method = method;
    this.url = url;
    this.async = async;
  };
  FakeXHR.prototype.setRequestHeader = function (name, value) {
    this.requestHeaders[name] = value;
  };
  FakeXHR.prototype.send = function (body) {
    this.body = body === undefined ? null : body;
    this.json = typeof body === 'string' ? JSON.parse(body) : null;
    if (o.xhr === 'down') this.fail();
    else if (o.xhr === 'timeout') this.expire();
    else if (o.xhr && typeof o.xhr === 'object') this.respond(o.xhr.status, o.xhr.body);
  };
  FakeXHR.prototype.respond = function (status, body) {
    this.status = status;
    this.responseText = body === undefined ? '' : (typeof body === 'string' ? body : JSON.stringify(body));
    if (this.onload) this.onload();
  };
  FakeXHR.prototype.fail = function () {
    this.status = 0;
    if (this.onerror) this.onerror();
  };
  FakeXHR.prototype.expire = function () {
    this.status = 0;
    if (this.ontimeout) this.ontimeout();
  };

  const origPlay = spy();
  const origPlaylist = spy();
  const origSubtitles = spy();

  const Lampa = {
    Player: { play: origPlay, playlist: origPlaylist, subtitles: origSubtitles },
    Select: {
      show: spy(function (params) {
        if (o.selectThrows) throw new Error('select is broken');
        selects.push(params);
      }),
      close: spy(function () {
        // Lampa's close() runs the menu's onBack.
        const params = selects[selects.length - 1];
        if (params && params.onBack) params.onBack();
      }),
    },
    Controller: {
      enabled: function () {
        return { name: o.controller, controller: Lampa.Controller.added[o.controller] || {} };
      },
      added: {},
      add: spy(function (name, calls) { Lampa.Controller.added[name] = calls; }),
      // Like Lampa: the named controller becomes active and its toggle() runs.
      toggle: spy(function (name) {
        o.controller = name;
        const calls = Lampa.Controller.added[name];
        if (calls && calls.toggle) calls.toggle();
      }),
      collectionSet: spy(),
      collectionFocus: spy(),
      collectionAppend: spy(),
    },
    Noty: { show: spy() },
    Storage: {
      get: function (name, empty) {
        return Object.prototype.hasOwnProperty.call(o.storage, name) ? o.storage[name] : empty;
      },
      set: function (name, value) { o.storage[name] = value; },
    },
    Utils: { putScriptAsync: spy(), hash: spy(lampaHash) },
    Timeline: {
      view: spy(function (hash) { return { hash: hash, percent: 0, time: 0, duration: 0 }; }),
    },
    Activity: {
      active: function () { return o.activity; },
      // Like Lampa: build the component, create it and start it.
      push: spy(function (object) {
        const Screen = Lampa.Component.added[object.component];
        if (!Screen) return;
        const screen = new Screen(object);
        screen.activity = { loader: spy(), toggle: spy() };
        screen.create();
        screen.start();
        screens.push(screen);
      }),
      backward: spy(),
    },
    Api: {
      img: function (src, size) { return 'https://image.tmdb.org/t/p/' + size + src; },
      sources: {
        tmdb: {
          seasons: spy(function (card, list, oncomplete) {
            if (o.seasons === 'never') return;
            if (o.seasons && typeof o.seasons === 'object') oncomplete(o.seasons);
            else seasonCallbacks.push(oncomplete);
          }),
        },
      },
    },
  };

  if (o.lang) {
    // Like Lampa: texts per language code, the default language (ru) when a text or the
    // language is missing, and the key itself when no language has it.
    const langs = { ru: {}, en: {}, uk: {}, be: {}, zh: {}, pt: {}, bg: {}, he: {}, cs: {}, ro: {}, fr: {}, pl: {}, es: {} };
    Lampa.Lang = {
      langs: langs,
      add: spy(function (data) {
        Object.keys(data).forEach(function (name) {
          Object.keys(data[name]).forEach(function (code) {
            if (langs[code]) langs[code][name] = data[name][code];
          });
        });
      }),
      translate: function (name) {
        const code = langs[o.lang] ? o.lang : 'ru';
        return langs[code][name] || langs.ru[name] || name;
      },
    };
  }

  if (!o.noUi) {
    Lampa.Component = {
      added: {},
      add: spy(function (name, Screen) { Lampa.Component.added[name] = Screen; }),
    };
    Lampa.Listener = {
      follow: spy(function (name, handler) { appListeners.push({ name: name, handler: handler }); }),
    };
    Lampa.SettingsApi = { addComponent: spy(), addParam: spy() };
    Lampa.Scroll = function () {
      const element = new FakeElement('div');
      this.render = function () { return element; };
      this.append = function (child) { element.append(child); };
      this.minus = spy();
      this.reset = spy();
      this.destroy = spy();
    };
  }

  const context = {
    Lampa: Lampa,
    XMLHttpRequest: FakeXHR,
    console: console,
    setTimeout: function (fn, ms) {
      timers.push({ fn: fn, ms: ms, cleared: false });
      return timers.length;
    },
    clearTimeout: function (id) {
      if (timers[id - 1]) timers[id - 1].cleared = true;
    },
    setInterval: function (fn, ms) {
      intervals.push({ fn: fn, ms: ms, cleared: false });
      return intervals.length;
    },
    clearInterval: function (id) {
      if (intervals[id - 1]) intervals[id - 1].cleared = true;
    },
  };
  if (o.appready) context.appready = true;
  if (!o.noUi) {
    context.$ = fakeJQuery({
      '.menu .menu__list': menuList,
      '.head .open--search': o.noSearchIcon ? new FakeList([]) : searchIcon,
      '.head .head__actions': headActions,
    });
  }
  Object.assign(context, o.window);
  context.window = context;
  vm.createContext(context);

  const source = render(fs.readFileSync(SOURCE_PATH, 'utf8'), o.server, o.token, o.lampac);

  function run() {
    vm.runInContext(source, context, { filename: 'plugin.js' });
  }
  run();

  return {
    Lampa: Lampa,
    window: context,
    origPlay: origPlay,
    origPlaylist: origPlaylist,
    origSubtitles: origSubtitles,
    selects: selects,
    requests: requests,
    seasonCallbacks: seasonCallbacks,
    timers: timers,
    intervals: intervals,
    screens: screens,
    menuList: menuList,
    headActions: headActions,
    lastScreen: function () { return screens[screens.length - 1]; },
    // Lampa's 'app' event, e.g. sendApp('ready') once the interface is built.
    sendApp: function (type) {
      context.appready = context.appready || type === 'ready';
      appListeners.filter(function (l) { return l.name === 'app'; }).forEach(function (l) { l.handler({ type: type }); });
    },
    // Lampa's 'full' event for a card screen: opens a fake card screen for the card (attached to
    // the document body) and sends the event with the given type ('complite' once the card is
    // built). Returns the screen; screen.remove() closes it.
    openCard: function (card, type, render) {
      const screen = render || fakeCardRender();
      if (!render) documentBody.append(screen);
      const event = {
        type: type || 'complite',
        object: { activity: { render: function () { return screen; } }, card: card },
        data: { movie: card },
      };
      appListeners.filter(function (l) { return l.name === 'full'; }).forEach(function (l) { l.handler(event); });
      return screen;
    },
    // Runs every interval that is still set, once, as if its period had passed.
    tick: function () {
      intervals.slice().forEach(function (t) {
        if (!t.cleared) t.fn();
      });
    },
    activeIntervals: function () { return intervals.filter(function (t) { return !t.cleared; }); },
    notices: function () { return Lampa.Noty.show.calls.map(function (c) { return c[0]; }); },
    reload: run,
    lastSelect: function () { return selects[selects.length - 1]; },
    choose: function (title) {
      // Lampa hides the select first and then calls onSelect with the chosen item.
      const params = selects[selects.length - 1];
      const item = params.items.filter(function (i) { return i.title === title; })[0];
      if (!item) throw new Error('no menu item ' + title);
      if (item.onSelect) item.onSelect(item);
      else params.onSelect(item);
    },
    back: function () {
      selects[selects.length - 1].onBack();
    },
    runTimers: function () {
      timers.slice().forEach(function (t) {
        if (!t.cleared) {
          t.cleared = true;
          t.fn();
        }
      });
    },
  };
}

module.exports = { load: load, SOURCE_PATH: SOURCE_PATH, FakeElement: FakeElement, lampaHash: lampaHash };
