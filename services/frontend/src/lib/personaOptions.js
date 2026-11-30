import { computed, watch } from 'vue'
import { request } from './api.js'
import { LIVE } from './mode.js'
import { store } from './store.js'
import { MAX_JUDGES, RANKS, STANCES, affinityOf, selectAffinity, newSeat } from './panel.js'
import { FACE_IDS, FACE_META } from './faces.js'
import { createPersonaOptionsCache, groupAvatars, validPanel } from './personaOptionsCache.js'

const cache = createPersonaOptionsCache(() => request('GET', '/persona-options'))
const account = computed(() => store.user?.id ?? store.user?.email)
watch(account, cache.invalidate, { flush: 'sync' })

const mockGenders = ['남', '여'].map(name => ({ code: name, name }))
const mockAvatars = FACE_IDS.map(avatarId => ({
  avatarId, genderCode: FACE_META[avatarId].genderLabel, ageGroup: FACE_META[avatarId].age,
}))

// 로그인 직후(전환 화면) 미리 받아 두기 · 심사위원 설정을 열 때 최신으로 다시 받기
export function prefetchPersonaOptions() { if (LIVE && account.value) return cache.load() }
export function refreshPersonaOptions() { if (LIVE && account.value) return cache.refresh() }
export const personaOptionsData = () => cache.data.value

export function usePersonaOptions(mockFields = () => []) {
  function reload() {
    if (LIVE && account.value) return cache.load()
  }
  watch(account, reload, { immediate: true })
  const fields = computed(() => LIVE ? (cache.data.value?.fields ?? []).map(row => row.name) : mockFields())
  const ranks = computed(() => LIVE ? (cache.data.value?.positions ?? []).map(row => row.name) : RANKS)
  const stances = computed(() => LIVE ? (cache.data.value?.affinities ?? []).map(row => ({
    code: row.code, k: row.name, key: affinityOf({ affinityCode: row.code }).key,
  })) : STANCES)
  const groups = computed(() => LIVE
    ? groupAvatars(cache.data.value?.avatars ?? [], cache.data.value?.genders ?? [])
    : groupAvatars(mockAvatars, mockGenders))
  function addPanelSeat(used) {
    const seat = newSeat(fields.value[0], used)
    if (LIVE) {
      if (!ranks.value.includes(seat.rank)) seat.rank = ranks.value[0] ?? ''
      const affinity = stances.value.find(option => option.code === seat.affinityCode)
        ?? stances.value.find(option => option.code === 'DEV_SEED') ?? stances.value[0]
      selectAffinity(seat, affinity ?? { code: null, k: '' })
      const avatars = cache.data.value?.avatars ?? []
      const choice = avatars.find(avatar => !used.includes(avatar.avatarId)) ?? avatars[0]
      seat.avatarId = choice?.avatarId ?? null
    }
    return seat
  }
  function isPanelValid(panel) {
    if (!LIVE) return panel?.length > 0 && panel.length <= MAX_JUDGES
    return !cache.loading.value && !cache.failed.value && validPanel(panel, cache.data.value)
  }
  return { isPanelValid, addPanelSeat, fields, ranks, stances, groups, loading: cache.loading, failed: cache.failed, reload }
}
