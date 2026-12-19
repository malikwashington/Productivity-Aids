// flags.test.js - node js/flags.test.js   (built-in node:test, no packages)
'use strict';
const test = require('node:test');
const assert = require('node:assert');
const path = require('path');
const { Flags, bucket, validate } = require('./flags.js');

const FIX = path.join(__dirname, '..', 'tests', 'fixtures', 'flags.json');

test('bucket is stable and in range', () => {
  assert.strictEqual(bucket('f', 's'), bucket('f', 's'));
  for (let i = 0; i < 200; i++) { const b = bucket('x', `u${i}`); assert.ok(b >= 0 && b < 10000); }
});

test('evaluation order', () => {
  const prod = Flags.load(FIX, 'prod');
  assert.strictEqual(prod.evaluate('nope', 'u').reason, 'undefined');
  assert.strictEqual(prod.evaluate('killed', 'u').reason, 'killed');
  assert.strictEqual(prod.enabled('new-checkout', 'vip'), true);
  assert.strictEqual(prod.evaluate('new-checkout', 'blocked').reason, 'denylist');
  assert.strictEqual(prod.evaluate('new-checkout', 'u1').reason, 'rollout-miss');
  const dev = Flags.load(FIX, 'dev');
  assert.strictEqual(dev.evaluate('new-checkout', 'u1').reason, 'rollout');
  assert.strictEqual(dev.enabled('old-banner'), true);
});

test('validate rejects bad config', () => {
  assert.ok(validate({ flags: { a: { rollout_percent: 101 } } }).length > 0);
  assert.ok(validate({ flags: { a: { env: { prod: { owner: 'x' } } } } }).length > 0);
  assert.throws(() => new Flags({}));
});
