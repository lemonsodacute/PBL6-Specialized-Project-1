import assert from 'node:assert/strict';
import test from 'node:test';
import { createFaceAbsenceReminder } from '../components/proctoring/faceAbsence.ts';

test('continuous face loss reminds once at 2 seconds, then rearms on return', () => {
  const check = createFaceAbsenceReminder();
  const missing = t => check('missing', t);
  assert.deepEqual([0, 500, 1400, 1999, 2000, 2200, 4100, 5000, 6100].map(missing),
    [false, false, false, false, true, false, false, false, false]);
  assert.equal(check('detected', 6300), false);
  assert.deepEqual([6600, 7600, 8600].map(missing), [false, false, true]);
});

test('unclear eyes, pose, partial faces and a second person are not absence', () => {
  for (const status of ['eyes', 'pose', 'landmarks', 'out_of_frame', 'multiple_faces', 'detected', undefined]) {
    const check = createFaceAbsenceReminder();
    for (const t of [0, 900, 1850]) assert.equal(check('missing', t), false);
    assert.equal(check(status, 1900), false);
    for (const t of [2050, 3000, 4000]) assert.equal(check('missing', t), false);
    assert.equal(check('missing', 4200), true);
  }
});

test('stale frames or missing samples do not complete an absence window', () => {
  const check = createFaceAbsenceReminder();
  for (const t of [0, 800, 800, 2001, 1900, 3000, 4000]) assert.equal(check('missing', t), false);
  assert.equal(check('missing', 4001), true);
});
