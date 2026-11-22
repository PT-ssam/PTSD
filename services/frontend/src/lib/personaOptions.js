import { computed, watch } from 'vue'
import { request } from './api.js'
import { LIVE } from './mode.js'
import { store } from './store.js'
import { RANKS, STANCES, newSeat } from './panel.js'
import { FACE_IDS, FACE_META } from './faces.js'
import { createPersonaOptionsCache, groupAvatars } from './personaOptionsCache.js'

const cache = createPersonaOptionsCache(() => request('GET', '/persona-options'))
const account = computed(() => store.user?.id ?? store.user?.email)
watch(account, cache.invalidate, { flush: 'sync' })

const mockGenders = ['남', '여'].map(name => ({ code: name, name }))
const mockAvatars = FACE_IDS.map(avatarId => ({
  avatarId, genderCode: FACE_META[avatarId].genderLabel, ageGroup: FACE_META[avatarId].age,
}))

export function usePersonaOptions(mockFields = () => []) {
  function reload() {
    if (LIVE && account.value) return cache.load()
  }
  watch(account, reload, { immediate: true })
  const fields = computed(() => LIVE ? (cache.data.value?.fields ?? []).map(row => row.name) : mockFields())
  const ranks = computed(() => LIVE ? (cache.data.value?.positions ?? []).map(row => row.name) : RANKS)
  const stances = computed(() => LIVE ? (cache.data.value?.affinities ?? []).map(row => ({
    k: row.name, key: STANCES.find(stance => stance.k === row.name)?.key ?? 'neutral',
  })) : STANCES)
  const groups = computed(() => LIVE
    ? groupAvatars(cache.data.value?.avatars ?? [], cache.data.value?.genders ?? [])
    : groupAvatars(mockAvatars, mockGenders))
  function addPanelSeat(used) {
    const seat = newSeat(fields.value[0], used)
    if (LIVE) {
      if (!ranks.value.includes(seat.rank)) seat.rank = ranks.value[0] ?? ''
      if (!stances.value.some(option => option.k === seat.stance)) seat.stance = stances.value[0]?.k ?? ''
      const avatars = cache.data.value?.avatars ?? []
      const choice = avatars.find(avatar => !used.includes(avatar.avatarId)) ?? avatars[0]
      seat.avatarId = choice?.avatarId ?? null
    }
    return seat
  }
  return { addPanelSeat, fields, ranks, stances, groups, loading: cache.loading, failed: cache.failed, reload }
}
