import test from 'node:test'
import assert from 'node:assert/strict'
import { habits } from '../src/lib/habits.js'

const M = ['정확성', '논리성', '설득력', '대응태도']
test('자주 하는 실수: 많이 나온 순서, 없으면 뺌', () => {
  const r = [{ questions: [
    { scores: [8, 8, 4, 8], tail: {} },
    { scores: [8, 8, 5, 8], tail: {} },
    { scores: [8, 8, 9, 8] },
    { scores: [8, 8, 9, 8] },
  ] }]
  const h = habits(r, M)
  assert.deepEqual(h.map((x) => x.k), ['metric', 'tail'])
  assert.equal(h[0].t, '설득력 점수가 낮은 답변이 가장 많습니다.')
  assert.deepEqual([h[0].n, h[0].of], [2, 4])
  assert.deepEqual(habits([], M), [])
})
