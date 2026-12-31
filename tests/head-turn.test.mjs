import assert from 'node:assert/strict';
import test from 'node:test';
import { createHeadTurnReminder, createEyeReminder } from '../components/proctoring/headTurn.ts';

for (const kind of ['GAZE_LEFT', 'GAZE_RIGHT', 'GAZE_UP', 'GAZE_DOWN', 'EYES_UNCLEAR']) {
  test(kind + ' requires three frames and 1s, then warns once', () => {
    const check = createEyeReminder();
    const sample = t => kind === 'EYES_UNCLEAR' ? check('eyes', undefined, t) : check('detected', kind, t);
    for (const t of [0, 500, 999]) assert.equal(sample(t), undefined);
    assert.equal(sample(1000), kind);
    for (const t of [1800, 2500, 3100]) assert.equal(sample(t), undefined);
    check('detected', 'GAZE_CENTER', 3200);
    assert.equal(sample(3300), undefined);
    assert.equal(sample(4050), undefined);
    assert.equal(sample(4300), kind);
  });
}

test('a blink, missing face, direction change and gaps break the eye timer', () => {
  const check = createEyeReminder();
  for (const [t, face, eyes] of [[0,'detected','GAZE_LEFT'],[700,'detected','GAZE_LEFT'],
    [800,'eyes'],[950,'detected','GAZE_LEFT'],[1600,'detected','GAZE_RIGHT'],
    [2300,'missing'],[3200,'eyes'],[4000,'eyes'],[5600,'eyes']]) {
    assert.equal(check(face, eyes, t), undefined);
  }
});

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

test('hidden eyes belong to a lowered or turned head, not to a second alert', () => {
  for (const head of ['HEAD_DOWN', 'HEAD_LEFT', 'HEAD_RIGHT']) {
    const eyes = createEyeReminder(), turn = createHeadTurnReminder(), alerts = [];
    for (let t = 0; t <= 4000; t += 400) {
      alerts.push(turn('eyes', head, t), eyes('eyes', undefined, t, head));
    }
    assert.deepEqual(alerts.filter(Boolean), [head]);
  }
});
