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
