import assert from 'node:assert/strict'
import test from 'node:test'
import { affinityCodeOf, affinityOf, intensity, sameSetup, selectAffinity, stanceCount } from '../src/lib/panel.js'
import { sameQuestionPanel } from '../src/lib/panelChanges.js'
import { sessionResult } from '../src/lib/scoring.js'

test('한글 기록과 서버 코드의 의미가 같으면 동일한 구성이다', () => {
  const old = [{ stance: '공격' }]
  const current = [{ affinityCode: 'CHALLENGING', stance: '도전적' }]
  assert.equal(affinityCodeOf(old[0]), current[0].affinityCode)
  assert.equal(sameQuestionPanel(old, current), true)
  assert.equal(sameSetup({ cats: [], panel: old }, { cats: [], panel: current }), true)
  assert.equal(stanceCount([...current, ...old])[0].n, 2)
  assert.equal(intensity(current).key, 'high')
})

test('서버 코드로 선택하며 같은 라벨의 다른 코드는 따로 집계한다', () => {
  const seat = { stance: '공격' }
  selectAffinity(seat, { code: 'DEV_SEED', k: '중립' })
  assert.equal(affinityCodeOf(seat), 'DEV_SEED')
  assert.equal(affinityOf(seat).level, 1)
  const other = { affinityCode: 'CUSTOM', stance: '중립' }
  assert.equal(sameQuestionPanel([seat], [other]), false)
  assert.equal(stanceCount([seat, other]).length, 2)
  assert.equal(affinityOf({ affinityCode: 'CUSTOM', stance: '공격' }).level, 1)
  assert.equal(intensity([{ affinityCode: 'FRIENDLY', stance: '번역 변경' }]).key, 'low')
})

test('한글 기록과 이름이 바뀐 동일 코드의 모의 점수가 같고 미등록 코드도 유한하다', () => {
  const scores = seat => sessionResult({ id: 'test', template: 'A', sessions: [
    { no: 1, setup: { cats: [], panel: [{ key: '기술', ...seat }] } },
  ] }, 1).questions.flatMap(q => q.scores)
  assert.deepEqual(scores({ stance: '우호' }), scores({ affinityCode: 'FRIENDLY', stance: '새 이름' }))
  assert.ok(scores({ affinityCode: 'NEW' }).every(v => v === null || Number.isFinite(v))) // null = 정확성 해당 없음(N/A)
})
