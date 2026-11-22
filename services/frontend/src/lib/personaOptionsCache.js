import { MAX_JUDGES, affinityCodeOf } from './panel.js'
import { shallowRef, ref } from 'vue'

export function createPersonaOptionsCache(fetchOptions) {
  const data = shallowRef(null)
  const loading = ref(false)
  const failed = ref(false)
  let session
  let pending

  function invalidate() {
    session = Symbol()
    pending = null
    data.value = null
    loading.value = failed.value = false
  }

  function load() {
    if (data.value || pending) return pending ?? Promise.resolve()
    const current = session
    failed.value = false
    loading.value = true
    pending = Promise.resolve().then(fetchOptions).then(result => {
      if (session !== current) return
      if (!['fields', 'positions', 'affinities', 'genders', 'avatars'].every(key => Array.isArray(result?.[key]))) {
        throw new Error('Invalid persona options')
      }
      data.value = result
    }).catch(() => {
      if (session === current) failed.value = true
    }).finally(() => {
      if (session === current) {
        loading.value = false
        pending = null
      }
    })
    return pending
  }
  return { data, loading, failed, load, invalidate }
}

export function groupAvatars(avatars, genders) {
  const names = new Map(genders.map(gender => [gender.code, gender.name]))
  const groups = new Map()
  for (const avatar of avatars) {
    const code = avatar.genderCode
    if (!groups.has(code)) groups.set(code, [])
    groups.get(code).push({ ...avatar, genderName: names.get(code) || '미지정' })
  }
  return groups
}

// 연습 참여자를 일부만 선택해도 저장할 전체 구성은 현재 선택지와 일치해야 한다.
export function validPanel(panel, options) {
  if (!options || !panel?.length || panel.length > MAX_JUDGES) return false
  return panel.every(seat => {
    const avatar = options.avatars.find(row => row.avatarId === seat.avatarId)
    return options.fields.some(row => row.name === seat.key)
      && options.positions.some(row => row.name === seat.rank)
      && options.affinities.some(row => row.code === affinityCodeOf(seat))
      && avatar != null && options.genders.some(row => row.code === avatar.genderCode)
  })
}
