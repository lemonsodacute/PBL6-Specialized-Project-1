import assert from 'node:assert/strict';
import test from 'node:test';
import { createGazeDownReminder, createHeadTurnReminder } from '../components/proctoring/headTurn.ts';

for (const side of ['HEAD_LEFT', 'HEAD_RIGHT', 'HEAD_DOWN']) {
  test(side + ' needs two seconds of one direction and reminds once until return', () => {
    const check = createHeadTurnReminder();
    for (const t of [0, 400, 900, 1200, 1999]) assert.equal(check('detected', side, t), undefined);
    assert.equal(check('detected', side, 2000), side);
    for (const t of [2200, 2500, 3600, 7800]) assert.equal(check('detected', side, t), undefined);
    check('detected', 'HEAD_NEUTRAL', 8000);
    for (const t of [8200, 8700, 9200]) assert.equal(check('eyes', side, t), undefined);
    assert.equal(check('eyes', side, 10200), side);
  });
}

test('a short blink can bridge head samples but never raises a warning', () => {
  const check = createHeadTurnReminder();
  for (const t of [0, 400, 900, 1400, 1800]) check('detected', 'HEAD_LEFT', t);
  assert.equal(check('eyes', undefined, 2050), undefined);
  assert.equal(check('detected', 'HEAD_LEFT', 2200), 'HEAD_LEFT');
});

test('neutral face, missing face, multiple faces and side changes reset the window', () => {
  for (const [status, head] of [['detected','HEAD_NEUTRAL'],['multiple_faces'],['missing'],
      ['detected','HEAD_RIGHT'],['detected','HEAD_DOWN']]) {
    const check = createHeadTurnReminder();
    for (const t of [0, 500, 1200, 1800]) check('detected', 'HEAD_LEFT', t);
    assert.equal(check(status, head, 1900), undefined);
    for (const t of [2000, 2800, 3000, 3900]) assert.equal(check('detected', 'HEAD_LEFT', t), undefined);
    assert.equal(check('detected', 'HEAD_LEFT', 4000), 'HEAD_LEFT');
  }
});

test('stalled video and eye-only glances cannot time a head turn', () => {
  const check = createHeadTurnReminder();
  for (const t of [0, 300, 1000, 1500, 2300]) assert.equal(check('detected', 'HEAD_NEUTRAL', t), undefined);
  for (const t of [2600, 2800, 3000, 3000, 5000, 5400, 5900]) {
    assert.equal(check('detected', 'HEAD_RIGHT', t), undefined);
  }
  check('eyes', undefined, 6200);
  assert.equal(check('detected', 'HEAD_RIGHT', 6700), undefined);
  assert.equal(check('detected', 'HEAD_RIGHT', 7100), undefined);
});

test('eye-only down needs its own two-second window, and a fresh sample after blinking', () => {
  const eyes = createGazeDownReminder();
  const head = createHeadTurnReminder();
  for (const t of [0, 400, 1000, 1500, 1850]) {
    assert.equal(head('detected', 'HEAD_NEUTRAL', t), undefined);
    assert.equal(eyes('detected', 'GAZE_DOWN', t), false);
  }
  assert.equal(eyes('eyes', undefined, 2000), false);
  assert.equal(eyes('detected', 'GAZE_DOWN', 2200), true);
  for (const t of [2450, 2750, 3000]) assert.equal(eyes('detected', 'GAZE_DOWN', t), false);
  eyes('detected', 'GAZE_CENTER', 3400);
  for (const t of [3600, 4000, 4700, 5200]) assert.equal(eyes('detected', 'GAZE_DOWN', t), false);
  assert.equal(eyes('detected', 'GAZE_DOWN', 5600), true);
});

test('a glance, a stale frame, a long blink or unreliable eyes cannot sustain a down warning', () => {
  for (const [status, direction] of [['missing'], ['eyes'], ['multiple_faces'], ['out_of_frame'],
    ['detected','GAZE_LEFT'], ['detected','GAZE_UP'], ['detected','GAZE_CENTER']]) {
    const check = createGazeDownReminder();
    for (const t of [0, 500, 1050, 1700]) assert.equal(check('detected', 'GAZE_DOWN', t), false);
    assert.equal(check(status, direction, 2040), false);
    for (const t of [2400, 2400, 3000, 3700, 4150]) assert.equal(check('detected', 'GAZE_DOWN', t), false);
    assert.equal(check('detected', 'GAZE_DOWN', 4400), true);
  }
  const check = createGazeDownReminder();
  for (const t of [0, 300, 300, 300, 1700, 2100, 2650]) assert.equal(check('detected', 'GAZE_DOWN', t), false);
});
