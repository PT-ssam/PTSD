import test from 'node:test'
import assert from 'node:assert/strict'
import { nounEnd, topicOf } from '../src/lib/questionText.js'

test('summary lines end as nouns', () => {
  assert.equal(nounEnd('면접과 제안 발표의 목적 차이를 비교 기준으로 제시한 점이 좋았습니다.'), '면접과 제안 발표의 목적 차이를 비교 기준으로 제시함')
  assert.equal(nounEnd('경험을 되짚으려 하신 점은 좋습니다.'), '경험을 되짚으려 함')
  assert.equal(nounEnd('판정 방법이 빠졌습니다.'), '판정 방법이 빠짐')
  assert.equal(nounEnd('산정 방법에 답하지 않았습니다.'), '산정 방법에 답하지 않음')
  assert.equal(nounEnd('이어지는지 알기 어렵습니다.'), '이어지는지 알기 어려움')
  assert.equal(nounEnd('근거가 부족합니다.'), '근거가 부족함')
  assert.equal(nounEnd('첫 적용 시점을 명시하세요.'), '첫 적용 시점을 명시해야 함')
  assert.equal(nounEnd('개인 계획과 구분해 말씀해 주세요.'), '개인 계획과 구분해 말씀해야 함')
  assert.equal(nounEnd('이미 명사형으로 끝남'), '이미 명사형으로 끝남')
})

test('question topics keep the object noun instead of a dangling modifier', () => {
  assert.equal(topicOf('학습에서 적용으로 넘어가는 첫 마일스톤을 12개월 일정의 어느 시점에 두시겠습니까?'), '학습에서 적용으로 넘어가는 첫 마일스톤')
  assert.equal(topicOf('선택한 영역이 별도 도메인이라는 점은 무엇을 비교해 설명하시겠습니까?'), '선택한 영역이 별도 도메인이라는 점')
  assert.equal(topicOf('프로젝트별 사용자 검증에 필요한 시간과 비용은 어떻게 산정하시겠습니까?'), '프로젝트별 사용자 검증에 필요한 시간과 비용')
})

test('topics drop leading conditions and read as noun phrases', () => {
  assert.equal(topicOf('발표 잘 들었습니다. 새 도메인을 고를 때 기존 시뮬레이터 경험의 활용 가능성과 해당 도메인의 문제 해결 필요성 중 어느 쪽에 우선순위를 두실지 근거를 설명해 주시겠습니까?'), '활용 가능성 vs 문제 해결 필요성')
  assert.equal(topicOf('AI Agent 프로젝트 2건 이상을 완성하는 데 필요한 학습·구현 시간을 프로젝트별로 어떻게 배분하시겠습니까?'), '프로젝트별 학습·구현 시간')
  assert.equal(topicOf('교육이 전액 무상이라는 조건을 반영할 때, 개인이 부담할 수 있는 비용은 어떤 항목으로 나누어 산정하시겠습니까?'), '개인이 부담할 수 있는 비용')
  assert.equal(topicOf('2027년 1월 교육 시작을 기준으로, 학습에서 프로젝트 적용으로 넘어가는 첫 마일스톤을 12개월 일정의 어느 시점에 두시겠습니까?'), '학습에서 프로젝트 적용으로 넘어가는 첫 마일스톤')
  assert.equal(topicOf('좋은 설명 감사합니다. 프로젝트 건수와 적용 도메인 수를 혼동하지 않도록 각각 어떤 단위로 집계하시겠습니까?'), '프로젝트 건수와 적용 도메인 수 구분')
  assert.equal(topicOf('근거가 충분해 보이지 않는데요, 12개월 계획에서 각 AI Agent 프로젝트의 사용자 검증을 어느 단계에 배치하시겠습니까?'), 'AI Agent 프로젝트의 사용자 검증')
  assert.equal(topicOf('각 프로젝트에서 실제 사용자가 결과물을 사용했는지는 어떤 기록으로 확인하시겠습니까?'), '프로젝트에서 실제 사용자의 결과물 사용 여부')
  assert.equal(topicOf('AI Agent 프로젝트의 완성 여부를 사용자 검증과 별도로 판단할 기능적 완료 기준은 무엇입니까?'), '기능적 완료 기준')
})

test('topics keep nouns whose last syllable looks like a particle', () => {
  assert.equal(topicOf('사업 결과 보고와 성과 분석 중 어느 쪽을 먼저 하시겠습니까?'), '사업 결과 보고 vs 성과 분석')
  assert.equal(topicOf('운영 역할 분담과 보안 권한 관리 중 어느 쪽에 우선순위를 두시겠습니까?'), '운영 역할 분담 vs 보안 권한 관리')
  assert.equal(topicOf('평가 기준이 명확한지 어떻게 확인하시겠습니까?'), '평가 기준 명확 여부')
  assert.equal(topicOf('외부 평가 기관이 결과를 반영했는지 어떤 자료로 확인하시겠습니까?'), '외부 평가 기관의 결과 반영 여부')
  assert.equal(topicOf('개인 역량 확인 절차와 교육 운영 기간 산정 근거는 무엇입니까?'), '개인 역량 확인 절차와 교육 운영 기간 산정 근거')
})
