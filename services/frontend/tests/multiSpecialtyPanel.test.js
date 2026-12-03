import test from 'node:test'
import assert from 'node:assert/strict'
import { sameJudge, normalizeSubs } from '../src/lib/panel.js'
import { seatFromServer, draftOf, questionReadiness, isLegacyNullSpecialtySeat, specialties } from '../src/lib/livePanel.js'

test('seatFromServer maps multi-specialties array and falls back to single specialty', () => {
  const seat = seatFromServer({
    personaId: '10',
    name: '기술 위원',
    field: { id: '2', code: 'TECHNOLOGY', name: '기술' },
    position: { id: '1', code: 'PRACTITIONER', name: '실무진' },
    affinity: { id: '3', code: 'CHALLENGING', name: '공격' },
    gender: { id: '1', code: 'MALE', name: '남성' },
    specialties: [
      { id: '101', name: '인증·권한 설계' },
      { id: '102', name: '데이터 이관 검증' },
    ],
  })
  assert.deepEqual(seat.subs, ['인증·권한 설계', '데이터 이관 검증'])
  assert.equal(seat.sub, '인증·권한 설계, 데이터 이관 검증')
})

test('draftOf resolves sorted deduplicated specialtyIds for multi-select', () => {
  const project = { id: '99' }
  specialties['99'] = {
    기술: [
      { specialtyId: '201', name: '인증·권한 설계' },
      { specialtyId: '202', name: '데이터 이관 검증' },
      { specialtyId: '203', name: '성능 검증' },
    ],
  }
  const options = {
    fields: [{ id: '2', code: 'TECHNOLOGY', name: '기술' }],
    positions: [{ id: '1', code: 'PRACTITIONER', name: '실무진' }],
    genders: [{ id: '1', code: 'MALE', name: '남성' }],
    affinities: [{ id: '3', code: 'CHALLENGING', name: '공격' }],
    avatars: [{ avatarId: 'a1', genderCode: 'MALE' }],
  }
  const draft = draftOf(project, {
    name: '기술 위원',
    key: '기술',
    rank: '실무진',
    stance: '공격',
    affinityCode: 'CHALLENGING',
    avatarId: 'a1',
    subs: ['데이터 이관 검증', '인증·권한 설계', '데이터 이관 검증'],
  }, options)

  assert.deepEqual(draft.specialtyIds, ['201', '202'])
  assert.equal(draft.specialtyId, '201')
})

test('sameJudge treats reordered multi-specialties as identical', () => {
  const genderOf = () => 'MALE'
  const a = { key: '기술', subs: ['인증·권한 설계', '데이터 이관 검증'], rank: '실무진', affinityCode: 'NEUTRAL', avatarId: 'a1' }
  const b = { key: '기술', subs: ['데이터 이관 검증', '인증·권한 설계'], rank: '실무진', affinityCode: 'NEUTRAL', avatarId: 'a2' }
  const c = { key: '기술', subs: ['인증·권한 설계'], rank: '실무진', affinityCode: 'NEUTRAL', avatarId: 'a1' }
  assert.equal(sameJudge(a, b, genderOf), true)
  assert.equal(sameJudge(a, c, genderOf), false)
  assert.deepEqual(normalizeSubs({ sub: 'A, B, A' }), ['A', 'B'])
})

test('questionReadiness combines multi-specialties and fieldDataId accurately', () => {
  const project = { id: '100' }
  specialties['100'] = {
    기술: [
      { specialtyId: '301', name: 'AI·SW 교육과정 설계' },
      { specialtyId: '302', name: '교육용 교구 활용' },
      { specialtyId: '303', name: '스마트팩토리 AI 모델링' },
    ],
  }
  const options = {
    fields: [{ id: '2', code: 'TECHNOLOGY', name: '기술' }],
    positions: [{ id: '1', code: 'PRACTITIONER', name: '실무진' }],
    genders: [{ id: '1', code: 'MALE', name: '남성' }],
    affinities: [{ id: '3', code: 'CHALLENGING', name: '공격' }],
    avatars: [{ avatarId: 'a1', genderCode: 'MALE' }],
  }
  const seat = seatFromServer({
    personaId: '59',
    name: '기술 위원',
    field: { id: '2', code: 'TECHNOLOGY', name: '기술' },
    position: { id: '1', code: 'PRACTITIONER', name: '실무진' },
    affinity: { id: '3', code: 'CHALLENGING', name: '공격' },
    gender: { id: '1', code: 'MALE', name: '남성' },
    avatarId: 'a1',
    fieldDataId: '77',
    fieldDataTitle: '현장 기술 Q&A',
    specialties: [
      { id: '301', name: 'AI·SW 교육과정 설계' },
      { id: '302', name: '교육용 교구 활용' },
    ],
  })
  assert.equal(seat.personaFieldId, '2')
  assert.equal(seat.fieldDataId, '77')
  assert.equal(seat.fieldDataTitle, '현장 기술 Q&A')

  // 순서만 뒤집은 동일 세부분야 + 동일 현장데이터 → unchanged: true
  const reordered = { ...seat, subs: ['교육용 교구 활용', 'AI·SW 교육과정 설계'] }
  assert.equal(questionReadiness(project, reordered, options).unchanged, true)

  // 세부분야 축소({A, B} -> {A}) → unchanged: false
  const narrowed = { ...seat, subs: ['AI·SW 교육과정 설계'] }
  assert.equal(questionReadiness(project, narrowed, options).unchanged, false)

  // 세부분야 동일하지만 현장데이터 변경 → unchanged: false
  const otherFieldData = { ...seat, fieldDataId: '88' }
  assert.equal(questionReadiness(project, otherFieldData, options).unchanged, false)
})

test('legacy null-specialty seat is preserved when untouched but requires selection after field change', () => {
  const project = { id: '101' }
  specialties['101'] = {
    기술: [{ specialtyId: '401', name: '기술 요구 검토' }],
    사업: [{ specialtyId: '402', name: '필요성·목적' }],
  }
  const options = {
    fields: [
      { id: '2', code: 'TECHNOLOGY', name: '기술' },
      { id: '6', code: 'BUSINESS', name: '사업' },
    ],
    positions: [{ id: '1', code: 'PRACTITIONER', name: '실무진' }],
    genders: [{ id: '1', code: 'MALE', name: '남성' }],
    affinities: [{ id: '2', code: 'NEUTRAL', name: '중립' }],
    avatars: [{ avatarId: 'a1', genderCode: 'MALE' }],
  }
  const legacySeat = seatFromServer({
    personaId: '70',
    name: '구 기술 위원',
    field: { id: '2', code: 'TECHNOLOGY', name: '기술' },
    position: { id: '1', code: 'PRACTITIONER', name: '실무진' },
    affinity: { id: '2', code: 'NEUTRAL', name: '중립' },
    gender: { id: '1', code: 'MALE', name: '남성' },
    avatarId: 'a1',
    specialty: null,
    specialties: [],
  })
  assert.equal(isLegacyNullSpecialtySeat(legacySeat), true)
  const untouchedDraft = draftOf(project, legacySeat, options)
  assert.equal(untouchedDraft.specialtyIds, null)
  assert.equal(questionReadiness(project, legacySeat, options).unchanged, true)

  // 대분야 변경 시 레거시 예외 해제 → specialtyIds: []로 반환되어 저장 차단 대상이 됨
  const fieldChanged = { ...legacySeat, key: '사업', subs: [], sub: '' }
  assert.equal(isLegacyNullSpecialtySeat(fieldChanged), false)
  assert.deepEqual(draftOf(project, fieldChanged, options).specialtyIds, [])
})
