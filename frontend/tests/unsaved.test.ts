import { test } from 'node:test';
import assert from 'node:assert/strict';
import { hasUnsaved, hold, mayLeave } from '../src/lib/unsaved';

test('asks only while unsaved input is held', () => {
  const questions: string[] = [];
  const refuse = (q: string) => (questions.push(q), false);
  assert.equal(mayLeave(refuse), true);
  const first = hold();
  const second = hold();
  assert.equal(mayLeave(refuse), false);
  assert.equal(mayLeave(() => true), true);
  first();
  assert.equal(hasUnsaved(), true);
  second();
  assert.equal(mayLeave(refuse), true);
  assert.equal(questions.length, 1);
});
