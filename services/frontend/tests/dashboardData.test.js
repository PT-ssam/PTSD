import assert from 'node:assert/strict'
import test from 'node:test'
import { createScoreLoader, formatMetric, normalizeSessionScores, summarizeScores } from '../src/lib/dashboardData.js'

test('연습·실전이 섞인 회차를 오래된 순으로 정렬하고 모드별 최근 점수·증감을 계산한다', () => {
  const rows = [
    { sessionId: '30', mode: 'REAL', roundNumber: 2, completedAt: '2026-11-30T10:00:00Z', average: 8.4, metrics: { accuracy: 8.0, logic: 8.5, persuasiveness: 8.6, attitude: 8.5 }, durationMs: 600000 },
    { sessionId: '10', mode: 'PRACTICE', roundNumber: 1, completedAt: '2026-11-28T10:00:00Z', average: 6.5, metrics: { accuracy: 6.0, logic: 6.5, persuasiveness: 7.0, attitude: 6.5 }, durationMs: 300000 },
    { sessionId: '20', mode: 'REAL', roundNumber: 1, completedAt: '2026-11-29T10:00:00Z', average: 7.2, metrics: { accuracy: 7.0, logic: 7.2, persuasiveness: 7.4, attitude: 7.2 }, durationMs: 540000 },
  ]
  const summary = summarizeScores(rows)
  assert.deepEqual(summary.all.list.map((r) => r.sessionId), ['10', '20', '30'])
  assert.equal(summary.all.count, 3)
  assert.equal(summary.all.latest.average, 8.4)
  assert.equal(summary.all.delta, 1.2)
  assert.equal(summary.real.count, 2)
  assert.equal(summary.real.delta, 1.2)
  assert.equal(summary.practice.count, 1)
  assert.equal(summary.practice.delta, null)
})

test('첫 회차는 직전 대비 증감을 생략(null)한다', () => {
  const summary = summarizeScores([
    { sessionId: '1', mode: 'PRACTICE', roundNumber: 1, completedAt: '2026-11-30T01:00:00Z', average: 7.5, metrics: { accuracy: 7.5, logic: 7.5, persuasiveness: 7.5, attitude: 7.5 } },
  ])
  assert.equal(summary.all.count, 1)
  assert.equal(summary.all.delta, null)
  assert.deepEqual(summary.all.metricDeltas, [null, null, null, null])
})

test('빈 목록은 0건과 null 요약을 반환한다', () => {
  const summary = summarizeScores([])
  assert.equal(summary.all.count, 0)
  assert.equal(summary.all.latest, null)
  assert.equal(summary.all.delta, null)
})

test('지표가 null이면 '-'로 표시하고 나머지 지표로 평균을 계산한다', () => {
  const rows = normalizeSessionScores([
    { sessionId: '5', mode: 'REAL', roundNumber: 1, completedAt: '2026-11-30T02:00:00Z', metrics: { accuracy: null, logic: 8.0, persuasiveness: 9.0, attitude: 7.0 } },
  ])
  assert.equal(rows[0].metrics[0], null)
  assert.equal(formatMetric(rows[0].metrics[0]), '-')
  assert.equal(formatMetric(rows[0].metrics[1]), '8.0')
  assert.equal(rows[0].average, 8.0)
})

test('프로젝트를 빠르게 전환할 때 늦게 도착한 이전 응답은 stale로 무시한다', async () => {
  const pending = new Map()
  const loader = createScoreLoader((projectId) => new Promise((resolve) => pending.set(projectId, resolve)))
  const p1 = loader.load('101')
  const p2 = loader.load('202')
  pending.get('202')([{ sessionId: '200', mode: 'REAL', roundNumber: 1, average: 9.0, metrics: {} }])
  pending.get('101')([{ sessionId: '100', mode: 'PRACTICE', roundNumber: 1, average: 5.0, metrics: {} }])
  const r2 = await p2
  const r1 = await p1
  assert.equal(r2.stale, false)
  assert.equal(r2.rows[0].sessionId, '200')
  assert.equal(r1.stale, true)
  assert.equal(r1.rows, null)
})

test('이미 정규화된 행을 다시 요약해도 날짜 · 시간 · 지표가 그대로 남는다', () => {
  const once = normalizeSessionScores([
    { sessionId: 1, mode: 'PRACTICE', roundNumber: 1, completedAt: '2026-12-01T10:00:00Z', durationMs: 60000, metrics: { accuracy: 8, logic: 7, persuasiveness: 6, attitude: 9 } },
    { sessionId: 2, mode: 'REAL', roundNumber: 1, endedAt: '2026-12-02T10:00:00Z', durationMs: 120000, metrics: { accuracy: 9 } },
  ])
  const s = summarizeScores(once)
  assert.deepEqual(s.all.list.map((r) => r.at), ['2026-12-01T10:00:00Z', '2026-12-02T10:00:00Z'])
  assert.deepEqual(s.all.list.map((r) => r.dur), [60, 120])
  assert.deepEqual(s.all.list[0].metrics, [8, 7, 6, 9])
})
