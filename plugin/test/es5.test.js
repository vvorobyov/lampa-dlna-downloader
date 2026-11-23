'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const acorn = require('acorn');
const { SOURCE_PATH } = require('./lampa_stub');

const source = fs.readFileSync(SOURCE_PATH, 'utf8');

test('plugin.js parses as ES5', () => {
  assert.doesNotThrow(() => acorn.parse(source, { ecmaVersion: 5 }));
});

test('plugin.js is a single IIFE', () => {
  const ast = acorn.parse(source, { ecmaVersion: 5 });
  assert.equal(ast.body.length, 1);
  assert.equal(ast.body[0].type, 'ExpressionStatement');
  assert.equal(ast.body[0].expression.type, 'CallExpression');
});

test('each server placeholder appears exactly once', () => {
  ['"__LND_SERVER__"', '"__LND_TOKEN__"', '"__LND_LAMPAC__"'].forEach((placeholder) => {
    assert.equal(source.split(placeholder).length - 1, 1, placeholder);
  });
  assert.equal(source.split('__LND_').length - 1, 3);
});

test('plugin.js never closes a surrounding script element', () => {
  assert.equal(source.indexOf('</'), -1);
});

test('plugin.js uses XHR, not fetch', () => {
  assert.equal(/\bfetch\s*\(/.test(source), false);
});
