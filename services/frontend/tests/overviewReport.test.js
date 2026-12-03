import assert from 'node:assert/strict'
import test from 'node:test'
import { fieldReadiness, lowQuestions, overviewSessions } from '../src/lib/overviewReport.js'

const sc = (v) => ({ value: v, byPersona: {} })
const q = (no, pid, text, v) => ({
  no, askedByPersonaId: pid, questionRef: `r${no}`,
  turns: [{ kind: 'MAIN', turnId: `t${no}`, question: text, transcript: '답' }],
  scores: { ACCURACY: sc(v), LOGIC: sc(v), PERSUASIVENESS: sc(v), ATTITUDE: sc(v) },
})
const data = {
  personaFields: {},
  questionTopics: { r1: '투입 산정 근거', r2: '도메인 구분', r3: '투입 산정 근거' },
  sessions: [
    { sessionId: 1, mode: 'PRACTICE', roundNumber: 1, completedAt: '2026-12-01T00:00:00Z', personas: [{ personaId: 27, field: { name: '재무' } }, { personaId: 28, field: { name: '기술' } }],
      report: { mode: 'PRACTICE', questions: [q(1, 27, '투입을 어떻게 산정합니까?', 3), q(2, 28, '도메인은 어떻게 다릅니까?', 8)] } },
    { sessionId: 2, mode: 'REAL', roundNumber: 1, completedAt: '2026-12-02T00:00:00Z', personas: [{ personaId: 27, field: { name: '재무' } }],
      report: { mode: 'REAL', questions: [q(3, 27, '투입 근거는 무엇입니까?', 5)] } },
  ],
}

test('종합 API 응답을 회차 순 질문 목록으로 바꾸고 분야 · 주제를 붙인다', () => {
  const s = overviewSessions(data)
  assert.deepEqual(s.map((x) => [x.mode, x.seq]), [['practice', 1], ['real', 1]])
  assert.deepEqual(s[0].questions.map((x) => [x.field, x.title, x.avg]), [['재무', '투입 산정 근거', 3], ['기술', '도메인 구분', 8]])
})

test('분야별 준비도는 점수 낮은 순이고 처음 받은 회차 대비 변화를 낸다', () => {
  const rows = fieldReadiness(overviewSessions(data))
  assert.deepEqual(rows.map((r) => [r.name, r.n, r.got, r.diff, r.ok]), [['재무', 2, 4, 1, false], ['기술', 1, 8, null, true]])
})

test('점수가 낮았던 질문은 여러 번 낮은 주제가 먼저이고 7점 이상은 뺀다', () => {
  const rows = lowQuestions(overviewSessions(data))
  assert.deepEqual(rows.map((r) => [r.title, r.cnt, r.asked, r.last, r.who]), [['투입 산정 근거', 2, 2, 5, '재무 위원 · 실전 1회']])
})
