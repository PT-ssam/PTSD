import test from 'node:test'
import assert from 'node:assert/strict'
import { mapServerReport, formatEvidenceRef } from '../src/lib/sessionReportData.js'

test('mapServerReport maps summary, null metrics, RFP items, turns, and evidence refs', () => {
  const payload = {
    sessionId: '22',
    status: 'EVALUATED',
    report: {
      sessionId: '22',
      mode: 'REAL',
      durationMs: 125000,
      summary: { ACCURACY: null, LOGIC: 8, PERSUASIVENESS: 7, ATTITUDE: 9 },
      weakestCriterion: 'PERSUASIVENESS',
      weaknessesByRfpItem: [
        {
          itemKey: 'item-1',
          itemName: '사후관리 방안',
          points: 20,
          avg: { ACCURACY: null, LOGIC: 8, PERSUASIVENESS: 7, ATTITUDE: 9 },
          questionRefs: ['q-1'],
        },
      ],
      questions: [
        {
          questionRef: 'q-1',
          no: 1,
          askedByPersonaId: 'P1',
          itemKey: 'item-1',
          turns: [
            { turnId: 't1', kind: 'MAIN', question: '후속 행사 연결 담당자는 누구입니까?', transcript: '전담 매니저를 지정합니다.' },
            { turnId: 't2', kind: 'FOLLOWUP', question: '구체적인 연락 체계는?', transcript: '주간 보고로 공유합니다.' },
          ],
          scores: {
            LOGIC: { value: 8 },
            PERSUASIVENESS: { value: 7 },
            ATTITUDE: { value: 9 },
          },
          feedback: '담당자 역할을 더 구체적으로 제시하면 좋습니다.',
          improvedAnswer: '사업관리 담당자가 지역 메이커 페어 측과 직접 연계합니다.',
          evidence: [
            { fileType: 'PROPOSAL', page: 50, logicalPage: 50, section: '9. 사후관리 방안', quote: '우수팀 지역 메이커 페어 출전 지원' },
          ],
        },
      ],
    },
  }

  const vm = mapServerReport(payload, { projectName: 'AI 메이커', roundNumber: 2 })
  assert.equal(vm.projectName, 'AI 메이커')
  assert.equal(vm.modeLong, '실전 모의심사')
  assert.equal(vm.roundNumber, 2)
  assert.equal(vm.durSec, 125)
  assert.deepEqual(vm.metrics, [null, 8, 7, 9])
  assert.equal(vm.total, 8)
  assert.deepEqual(vm.counts, { q: 1, tail: 1, intr: 0 })
  assert.equal(vm.items.length, 1)
  assert.equal(vm.items[0].name, '사후관리 방안')
  assert.equal(vm.ordered[0].tails.length, 1)
  assert.equal(vm.ordered[0].refs.length, 1)
  assert.equal(vm.ordered[0].refs[0].label, '제안서 · 50쪽 · 9. 사후관리 방안')
  assert.equal(vm.ordered[0].refs[0].quote, '우수팀 지역 메이커 페어 출전 지원')
  assert.equal(vm.ordered[0].better, '사업관리 담당자가 지역 메이커 페어 측과 직접 연계합니다.')
})

test('formatEvidenceRef handles missing page and unknown fileType gracefully', () => {
  const ref = formatEvidenceRef({ fileType: 'RFP', quote: '배점 기준' })
  assert.equal(ref.label, 'RFP')
  assert.equal(ref.quote, '배점 기준')
  assert.equal(formatEvidenceRef(null), null)
})

test('보고서 원본 참조값과 본 질문의 답변이 있는 경우만 북마크할 수 있다', () => {
  const turns = [
    { turnId: 'main', kind: 'MAIN', question: '본 질문', transcript: '내 답변' },
    { turnId: 'interrupt', kind: 'INTERRUPTION', question: '끼어들기', transcript: '두 번째 답변' },
    { turnId: 'followup', kind: 'FOLLOWUP', question: '꼬리질문', transcript: '꼬리 답변' },
  ]
  const vm = mapServerReport({ sessionId: '77', report: { questions: [
    { questionRef: 'q-answered', no: 1, turns, feedback: '피드백' },
    { questionRef: 'q-blank', no: 2, turns: [{ ...turns[0], transcript: ' \t\n' }, turns[2]] },
    { questionRef: 'q-tail-only', no: 3, turns: [turns[2]] },
    { no: 4, turns },
  ] } })

  const [answered, blank, tailOnly, noRef] = vm.ordered
  assert.equal(answered.canBookmark, true)
  assert.equal(answered.questionRef, 'q-answered')
  assert.deepEqual(answered.turns.map(turn => turn.turnId), ['main', 'interrupt', 'followup'])
  assert.equal(answered.fb, '피드백')
  assert.equal(blank.canBookmark, false)
  assert.equal(tailOnly.canBookmark, false)
  assert.equal(noRef.rowKey, 3)
  assert.equal(noRef.questionRef, null)
  assert.equal(noRef.canBookmark, false)
})

test('레거시 질문 참조가 겹쳐도 렌더링 키는 다르고 북마크는 고유한 질문만 가능하다', () => {
  const turns = [{ kind: 'MAIN', question: '같은 참조값의 질문', transcript: '내 답변' }]
  const vm = mapServerReport({ report: { questions: [
    { questionRef: 'q', no: 1, turns, scores: { LOGIC: 8 } },
    { questionRef: 'q', no: 2, turns, scores: { LOGIC: 5 } },
    { questionRef: 'q:0', no: 3, turns, scores: { LOGIC: 9 } },
  ] } })
  assert.deepEqual(vm.ordered.map(({ rowKey, questionRef, canBookmark }) => [rowKey, questionRef, canBookmark]), [
    [0, 'q', false], [1, 'q', false], [2, 'q:0', true],
  ])
  assert.deepEqual(vm.good.map(({ rowKey }) => rowKey), [2, 0, 1])
  assert.deepEqual(vm.bad.map(({ rowKey }) => rowKey), [1, 0, 2])
})

test('evidence hint summarizes tables and long quotes instead of pasting them', async () => {
  const { evidenceHint } = await import('../src/lib/sessionReportData.js')
  assert.equal(evidenceHint('| 평가 항목 | 배점 | 내용 |\n|---|---|---|\n| 보안 | 20 | 망분리 |'), '표: 평가 항목 · 배점 · 내용')
  assert.equal(evidenceHint('내부망과 클라우드 구간은 망연계 솔루션을 거칩니다. 그 밖의 설명'), '내부망과 클라우드 구간은 망연계 솔루션을 거칩니다.')
  assert.equal(evidenceHint(''), '')
})
