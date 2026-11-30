import test from 'node:test'
import assert from 'node:assert/strict'
import { faceSvg } from '../src/lib/panel.js'

test('built-in faces follow the affinity: friendly smiles, challenging frowns', () => {
  const friendly = faceSvg({ avatarId: 'm1', affinityCode: 'FRIENDLY' })
  const neutral = faceSvg({ avatarId: 'm1', affinityCode: 'NEUTRAL' })
  const hostile = faceSvg({ avatarId: 'm1', affinityCode: 'CHALLENGING' })
  assert.match(neutral, /m1-neutral\.jpg/) // 11/30부터 16명 × 표정 3개 모두 사진
  assert.match(friendly, /m1-friendly\.jpg/)
  assert.match(hostile, /m1-hostile\.jpg/)
  assert.notEqual(friendly, neutral)
  assert.notEqual(hostile, neutral)
  assert.equal(faceSvg({ avatarId: 'm1' }), neutral) // 우호도가 없으면(프로필 고르기) 보통 표정
  assert.match(faceSvg({ avatarId: 'zz' }), /^<svg viewBox="0 0 48 48"/) // 모르는 id 는 기본 얼굴
})

test('accuracy is N/A for answers without factual claims and is left out of averages', async () => {
  const { sessionResult, meanOf } = await import('../src/lib/scoring.js')
  const res = sessionResult({ id: 'na', template: 'B', sessions: [{ no: 1, setup: { cats: [], panel: [{ key: '도메인' }, { key: '기술' }] } }] }, 1)
  const q = res.questions.find((x) => x.title === '발주기관의 핵심 문제')
  assert.equal(q.scores[0], null)
  assert.ok(q.scores.slice(1).every(Number.isFinite))
  assert.ok(Number.isFinite(res.metrics[0])) // 다른 질문 정확성으로만 평균
  assert.equal(meanOf([null, 4, 6]), 5)
})
