// Run with: npm test (Node's own test runner, no extra packages)
import assert from 'node:assert/strict';
import { test } from 'node:test';

import {
  alertKey,
  cardsSorted,
  cleanServer,
  countRows,
  headline,
  healthSummary,
  money,
  runTime,
} from './logic.ts';

test('cleanServer adds https and drops the slash', () => {
  assert.equal(cleanServer(' mtg.outmyfocus.com/ '), 'https://mtg.outmyfocus.com');
  assert.equal(cleanServer('https://mtg.outmyfocus.com'), 'https://mtg.outmyfocus.com');
  assert.equal(cleanServer('10.0.0.247:5000'), 'http://10.0.0.247:5000');
  assert.equal(cleanServer(''), '');
});

test('headline: offline beats everything', () => {
  const h = headline({ running: true }, 'No answer');
  assert.equal(h.tone, 'bad');
  assert.equal(h.title, "Can't reach SortR");
});

test('headline: running counts the cards in bins', () => {
  const h = headline({ running: true, tally: [{ bin: 1, label: 'Bulk', cards: 3 }, { bin: 2, label: '', cards: 1 }] });
  assert.equal(h.title, 'Sorting');
  assert.equal(h.detail, '4 cards so far');
  assert.equal(h.tone, 'good');
});

test('headline: a waiting card or full bin asks for help', () => {
  assert.equal(headline({ running: true, waiting: { message: 'Card not recognized' } }).title, 'A card needs you');
  const full = headline({ running: true, waiting: { kind: 'full', message: 'Bin 2 is full' } });
  assert.equal(full.title, 'A bin is full');
  assert.equal(full.detail, 'Bin 2 is full');
  assert.equal(full.tone, 'warn');
});

test('headline: stopped, ready and Pi errors', () => {
  assert.equal(headline({ running: false, done: 'Hopper empty' }).detail, 'Hopper empty');
  assert.equal(headline({ running: false }).title, 'Ready');
  assert.equal(headline({ error: "Can't reach the sorter's Pi" }).tone, 'bad');
  assert.equal(headline(null).title, 'Loading…');
});

test('cardsSorted and countRows', () => {
  assert.equal(cardsSorted(null), 0);
  const rows = countRows({ counts: { saved: 5, unsure: 1, unknown: 2, stuck: 1, double: 1 } });
  assert.deepEqual(rows.map(r => r.n), [5, 1, 2, 2]);
});

test('money is Canadian dollars', () => {
  assert.equal(money(1234.5), 'CA$1,234.50');
  assert.equal(money(null), 'CA$0.00');
});

test('runTime', () => {
  assert.equal(runTime(undefined), '');
  assert.equal(runTime(100, 130), '30 s');
  assert.equal(runTime(0.5, 0.5 + 125 * 60), '2 h 5 min');
});

test('alertKey only changes when something new needs attention', () => {
  assert.equal(alertKey({ running: true }), null);
  const a = alertKey({ waiting: { kind: 'full', name: 'Sol Ring' } });
  assert.equal(a, alertKey({ waiting: { kind: 'full', name: 'Sol Ring' } }));
  assert.notEqual(a, alertKey({ waiting: { name: 'Island' } }));
  assert.equal(alertKey({ warning: 'Bin 1 is full' }), 'warn:Bin 1 is full');
});

test('healthSummary puts the Pi temperature first', () => {
  const s = healthSummary({ overall: 'warn', pi: { temperature_c: 61.4 }, problems: [{ text: 'Camera: not found' }] });
  assert.equal(s.overall, 'warn');
  assert.deepEqual(s.lines, ['Pi 61 °C', 'Camera: not found']);
  assert.equal(healthSummary(null).overall, 'unknown');
});
