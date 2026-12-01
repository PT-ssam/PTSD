import test from 'node:test'
import assert from 'node:assert/strict'
import { sameJudge, normalizeSubs } from '../src/lib/panel.js'
import { seatFromServer, draftOf, specialties } from '../src/lib/livePanel.js'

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
