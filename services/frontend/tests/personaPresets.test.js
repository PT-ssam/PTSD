import test from 'node:test'
import assert from 'node:assert/strict'
import { deduplicatePresetLibrary, presetRosterKey, sameJudge } from "../src/lib/panel.js"
import { FACE_META } from "../src/lib/faces.js"
import { importMember, presetMember, personaPresets } from '../src/lib/personaPresets.js'

const options = {
  fields: [{ code: 'F', name: '재무' }], positions: [{ code: 'P', name: '위원' }],
  affinities: [{ code: 'A', name: '중립' }], genders: [{ code: 'G' }],
  avatars: [{ avatarId: '007', genderCode: 'G' }],
}
const member = { fieldCode: 'F', positionCode: 'P', genderCode: 'G', affinityCode: 'A', avatarId: '007', specialtyNames: ['B', 'A'] }

test('import/export preserves ordered specialties and only portable member fields', () => {
  const seat = importMember({ ...member, personaId: 'source', fieldDataId: 'private' }, options, () => ['A', 'B'])
  assert.equal(seat.personaId, undefined)
  assert.equal(seat.fieldDataId, undefined)
  assert.deepEqual(presetMember({ ...seat, fieldDataId: 9 }, options, seat.rank, seat.affinityCode, seat.subs), member)
})

test('partial specialty mismatch requires reselection and incompatible options stay blank', () => {
  const seat = importMember({ ...member, positionCode: '?', genderCode: '?' }, options, () => ['A'])
  assert.deepEqual(seat.subs, [])
  assert.equal(seat.rank, '')
  assert.equal(seat.avatarId, null)
})

test('preset API uses scoped reads and independent sharing and hide mutations', async t => {
  const calls = []
  t.mock.method(globalThis, 'fetch', async (url, init) => {
    if (url.endsWith('/csrf')) return Response.json({ data: { headerName: 'X-CSRF', token: 'test' } })
    calls.push([init.method, url, init.body && JSON.parse(init.body)])
    return init.method === 'GET' || init.method === 'POST'
      ? Response.json({ data: [] }, { status: init.method === 'POST' ? 201 : 200 })
      : new Response(null, { status: 204 })
  })
  await personaPresets.create('예시', [member])
  await personaPresets.list('mine')
  await personaPresets.list('shared')
  await personaPresets.detail('7')
  await personaPresets.sharing('7', true)
  await personaPresets.hide('7')
  await personaPresets.sharing('7', false)
  const path = '/api/persona-presets'
  assert.deepEqual(calls, [
    ['POST', path, { name: '예시', members: [member] }],
    ['GET', path + '?scope=mine', undefined], ['GET', path + '?scope=shared', undefined],
    ['GET', path + '/7', undefined], ['PUT', path + '/7/sharing', undefined],
    ['DELETE', path + '/7', undefined], ['DELETE', path + '/7/sharing', undefined],
  ])
})

test('mock preset identity includes the portrait while individual judge identity uses gender', () => {
  const judge = { key: '재무', rank: '팀장', stance: '중립', subs: ['A', 'B'], avatarId: 'f1' }
  const portrait = { ...judge, avatarId: 'f2' }
  const reordered = { ...judge, affinityCode: 'NEUTRAL', subs: ['B', 'A'] }
  const genderOf = id => FACE_META[id].genderLabel
  assert.equal(sameJudge(judge, portrait, genderOf), true)
  assert.notEqual(presetRosterKey([judge]), presetRosterKey([portrait]))
  assert.equal(presetRosterKey([judge, portrait]), presetRosterKey([portrait, reordered]))
  assert.notEqual(presetRosterKey([judge, judge, portrait]), presetRosterKey([judge, portrait, portrait]))
})

test('mock reload keeps portrait variants, hidden copies and other owners, collapsing visible duplicates', () => {
  const seat = { key: '재무', rank: '팀장', stance: '중립', sub: 'A, B', avatarId: 'f1' }
  const old = { id: 'old', ownerEmail: 'owner', panel: [seat], at: 1 }
  const recent = { ...old, id: 'recent', at: 2, panel: [{ ...seat, subs: ['B', 'A'] }] }
  const entries = [old, recent, { ...old, id: 'variant', panel: [{ ...seat, avatarId: 'f2' }] },
    { ...old, id: 'hidden', ownerHidden: true }, { ...old, id: 'other', ownerEmail: 'other' }]
  assert.deepEqual(deduplicatePresetLibrary(entries).map(row => row.id), ['recent', 'variant', 'hidden', 'other'])
})

test('automatic and explicit ranks match for presets and individual seats using the available positions', () => {
  const auto = { key: '재무', rank: '', avatarId: 'f1' }
  const explicit = { ...auto, rank: '임원' }
  const genderOf = id => FACE_META[id].genderLabel
  assert.equal(presetRosterKey([auto]), presetRosterKey([explicit]))
  assert.equal(sameJudge(auto, explicit, genderOf), true)
  assert.equal(sameJudge(auto, { ...auto, rank: '팀장' }, genderOf, ['팀장']), true)
  assert.equal(sameJudge(auto, explicit, genderOf, ['팀장']), false)
})

test('a specialty containing a pipe is distinct from two separate specialties', () => {
  const literal = { subs: ['A|B'], avatarId: 'f1' }
  const separate = { ...literal, subs: ['A', 'B'] }
  assert.equal(sameJudge(literal, separate, id => FACE_META[id].genderLabel), false)
  assert.notEqual(presetRosterKey([literal]), presetRosterKey([separate]))
})
