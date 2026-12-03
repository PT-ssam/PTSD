import { request } from './api.js'

const path = '/persona-presets'
const item = id => path + '/' + encodeURIComponent(id)
export const personaPresets = {
  list: scope => request('GET', path + '?scope=' + scope),
  detail: id => request('GET', item(id)),
  create: (name, members) => request('POST', path, { body: { name, members } }),
  sharing: (id, shared) => request(shared ? 'PUT' : 'DELETE', item(id) + '/sharing'),
  hide: id => request('DELETE', item(id)),
}

export function presetMember(seat, options, positionName, affinityCode, specialtyNames) {
  const code = (rows, name) => rows.find(row => row.name === name)?.code
  const avatar = options?.avatars.find(row => row.avatarId === seat.avatarId)
  const fieldCode = options && code(options.fields, seat.key)
  const positionCode = options && code(options.positions, positionName)
  const genderCode = avatar?.genderCode
  if (!fieldCode || !positionCode || !genderCode || !options.genders.some(row => row.code === genderCode)
      || !options.affinities.some(row => row.code === affinityCode)) {
    throw new Error('심사위원 선택지를 확인해 주세요.')
  }
  return { fieldCode, positionCode, genderCode, affinityCode, avatarId: String(avatar.avatarId), specialtyNames }
}

export function importMember(member, options, availableNames) {
  const name = (rows, code) => rows.find(row => row.code === code)?.name || ''
  const key = name(options.fields, member.fieldCode)
  const rank = name(options.positions, member.positionCode)
  const stance = name(options.affinities, member.affinityCode)
  const avatar = options.avatars.find(row => String(row.avatarId) === member.avatarId && row.genderCode === member.genderCode
    && options.genders.some(gender => gender.code === member.genderCode))
  const names = member.specialtyNames || []
  const available = availableNames(key)
  const subs = key && names.every(n => available.includes(n)) ? [...names] : []
  return { key, rank, stance, affinityCode: stance ? member.affinityCode : null,
    avatarId: avatar?.avatarId ?? null, subs, sub: subs.join(', '), added: true, imported: true }
}
