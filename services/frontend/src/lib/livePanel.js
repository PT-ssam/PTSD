// 백엔드 연결 모드: 심사위원 구성 불러오기 · 세부분야 · 한 번에 저장 · 질문 생성 상태
//   - 구성: 최근에 시작한 회차의 구성(없으면 자료 분석 때 만든 최초 5명)
//   - 세부분야: 제안마다 다름 (GET /project/{id}/persona-specialties)
//   - 저장: '확인' 한 번에 전체 명단을 보냄 (POST /project/{id}/persona-sets) → 새 구성 ID
//   - 바뀐 위원이 있으면 서버가 질문을 다시 만들고, 상태(GET …/persona-sets/{id}/status)가 끝날 때까지 '질문 생성 중'
import { pendingPercent, rememberProgress } from './livePreparation.js'
import { reactive, watch } from 'vue'
import { getProposal, store } from './store.js'
import { request } from './api.js'
import { affinityCodeOf, normalizeSubs } from './panel.js'

// 서버 위원 → 화면 자리. 서버가 정한 성별 · 얼굴(sv*)은 따로 남겨 두고, 바꾸지 않은 위원은 그대로 보냄
export function seatFromServer(m) {
  const list = Array.isArray(m.specialties) && m.specialties.length
    ? m.specialties
    : (m.specialty ? [m.specialty] : [])
  const subs = list.map((s) => s.name).filter(Boolean)
  const specialtyIds = [...new Set(list.map((s) => s.id).filter((id) => id != null).map(String))]
    .sort((a, b) => Number(a) - Number(b))
  return {
    id: 'sv' + m.personaId, personaId: m.personaId, name: m.name || '',
    key: m.field?.name || '', personaFieldId: m.field?.id ?? null, sub: subs.join(', '), subs,
    rank: m.position?.name || '',
    stance: m.affinity?.name || '', affinityCode: m.affinity?.code ?? null, avatarId: m.avatarId ?? null, added: false,
    fieldDataId: m.fieldDataId ?? null, fieldDataTitle: m.fieldDataTitle ?? null,
    svDraft: {
      name: m.name, positionId: m.position?.id, fieldId: m.field?.id, specialtyId: specialtyIds[0] ?? m.specialty?.id ?? null,
      specialtyIds,
      genderId: m.gender?.id, affinityId: m.affinity?.id,
    },
    svSpecialtyName: subs.join(', '), svFieldName: m.field?.name || '', svFieldDataId: m.fieldDataId ?? null,
    svGenderId: m.gender?.id ?? null, svGenderCode: m.gender?.code ?? null, svAvatarId: m.avatarId ?? null,
  }
}
// V011 이전 '분야 전체'(specialty=null)로 저장됐던 기존 위원이 대분야 변경 없이 유지 중인지 판별한다.
export const isLegacyNullSpecialtySeat = (seat) => !!(
  seat?.personaId && seat?.svDraft && !(seat.svDraft.specialtyIds?.length) && seat.key && seat.key === seat.svFieldName
)
const order = (list) => [...(list || [])].sort((a, b) => a.displayOrder - b.displayOrder)

// 얼굴이 없는 위원(최초 구성)은 그 위원 성별의 얼굴 중 아직 안 쓴 첫 얼굴 (열 때마다 같은 얼굴)
export function fillAvatars(panel, options) {
  const avatars = options?.avatars || []
  const used = new Set(panel.map((s) => s.avatarId).filter(Boolean))
  for (const s of panel) {
    if (s.avatarId) continue
    const a = avatars.find((x) => !used.has(x.avatarId) && (!s.svGenderCode || x.genderCode === s.svGenderCode)) || avatars.find((x) => !used.has(x.avatarId))
    if (a) { s.avatarId = a.avatarId; used.add(a.avatarId) }
  }
  return panel
}

// 심사 시작 전에 구성 받아 두기: p.base = 최초 구성(기본값 버튼), p.prep = 지금 쓸 구성
// knownSetId는 생성 실패 뒤에도 다시 편집할 수 있는 마지막 준비 구성이다.
export async function loadLivePrep(p) {
  const initial = await request('GET', `/project/${p.id}/personas/initial`)
  let latest = null
  // 시작한 회차가 있을 때만 (없으면 서버가 404를 주고 콘솔에 오류로 남음)
  if (p.sessionCount) { try { latest = await request('GET', `/project/${p.id}/sessions/latest/personas`) } catch { /* 회차 구성 없음 */ } }
  const src = latest?.personas?.length ? latest : initial
  let options = null
  try { options = await request('GET', '/persona-options') } catch { /* 얼굴은 설정 창에서 다시 채움 */ }
  const seats = (list) => fillAvatars(order(list).map(seatFromServer), options)
  p.base = seats(initial.personas)
  const panel = seats(src.personas)
  p.prep = { panel, progress: 100, personaSetId: src.personaSetId, knownSetId: src.personaSetId, knownPanel: panel }
  const savedId = rememberedSetId(p)
  if (!savedId || savedId === String(src.personaSetId)) return
  Object.assign(p.prep, { personaSetId: savedId, pending: true, progress: null })
  await watchGeneration(p, options, true)
}

// 세부분야: 제안별로 받아 둠. specialties[제안 id][분야 이름] = [{ specialtyId, name }]
export const specialties = reactive({})
export async function loadSpecialties(p, options) {
  const rows = await request('GET', `/project/${p.id}/persona-specialties`)
  // 분야 코드(FINANCE …) → 화면 이름(재무 …). 선택지를 아직 못 받았으면 여기서 받음
  const opts = options?.fields?.length ? options : await request('GET', '/persona-options')
  const nameOf = Object.fromEntries((opts?.fields || []).map((f) => [f.code, f.name]))
  specialties[p.id] = Object.fromEntries((rows || []).map((r) => [nameOf[r.fieldCode] || r.fieldCode, r.specialties || []]))
}
export const liveSubs = (p, key) => (specialties[p.id]?.[key] || []).map((s) => s.name)

// 화면 자리 → 서버 위원 설정(draft). 이름이 없으면(새로 추가한 위원) '분야 위원'
//   성별: 얼굴을 바꾸지 않았으면 서버가 정한 성별, 바꿨으면 고른 얼굴의 성별
export function draftOf(p, seat, options) {
  const pick = (list, ok) => list.find(ok)?.id
  const avatar = options.avatars.find((a) => a.avatarId === seat.avatarId)
  const keepGender = seat.svGenderId != null && (seat.avatarId === seat.svAvatarId || !avatar || avatar.genderCode === seat.svGenderCode)
  const fieldId = pick(options.fields, (x) => x.name === seat.key)
  const available = specialties[p.id]?.[seat.key] || []
  const selectedNames = normalizeSubs(seat)
  let specialtyIds = [...new Set(
    selectedNames
      .map((name) => available.find((s) => s.name === name)?.specialtyId)
      .filter((id) => id != null)
      .map(String),
  )].sort((a, b) => Number(a) - Number(b))
  if (!specialtyIds.length && fieldId === seat.svDraft?.fieldId && selectedNames.join(', ') === seat.svSpecialtyName) {
    specialtyIds = seat.svDraft?.specialtyIds || (seat.svDraft?.specialtyId != null ? [String(seat.svDraft.specialtyId)] : [])
  }
  const preserveLegacyNull = !specialtyIds.length && isLegacyNullSpecialtySeat(seat)
  return {
    name: seat.name || `${seat.key} 위원`,
    positionId: pick(options.positions, (x) => x.name === seat.rank),
    fieldId,
    specialtyId: specialtyIds[0] ?? null,
    specialtyIds: preserveLegacyNull ? null : specialtyIds,
    genderId: keepGender ? seat.svGenderId : pick(options.genders, (x) => x.code === avatar?.genderCode),
    affinityId: pick(options.affinities, (x) => x.code === affinityCodeOf(seat)),
  }
}

export function questionReadiness(p, seat, options) {
  const draft = draftOf(p, seat, options)
  if (!draft.positionId || !draft.fieldId || !draft.genderId || !draft.affinityId) return null
  const fieldDataId = seat.fieldDataId ?? null
  const unchanged = seat.svDraft && fieldDataId === seat.svFieldDataId
    && Object.keys(draft).every((key) => (
      key === 'specialtyIds'
        ? JSON.stringify(draft.specialtyIds || []) === JSON.stringify(seat.svDraft.specialtyIds || [])
        : draft[key] === seat.svDraft[key]
    ))
  return { draft, fieldDataId, unchanged }
}

const selectedSetKey = p => `ptsd:persona-set:${p.id}`
function rememberedSetId(p) {
  try { return globalThis.sessionStorage?.getItem(selectedSetKey(p)) } catch { return null }
}
function rememberSet(p, setId) {
  try { globalThis.sessionStorage?.setItem(selectedSetKey(p), setId) } catch { /* 현재 탭의 상태는 유지한다. */ }
}

const setPath = (p, setId) => `/project/${p.id}/persona-sets/${setId}`
async function readSavedPanel(p, setId, options, signal) {
  const saved = await request('GET', setPath(p, setId), { signal })
  return fillAvatars(order(saved.personas).map(seatFromServer), options)
}

// 확인을 누르면 명단과 자료 연결을 함께 저장한다.
export async function saveLivePanel(p, panel, options) {
  if (!options) throw new Error('심사위원 선택지를 불러오지 못했습니다. 잠시 뒤 다시 시도해 주세요.')
  const prep = p.prep
  const known = new Map((prep.knownPanel || []).map(seat => [String(seat.personaId), seat]))
  const members = panel.map(seat => {
    const previous = known.get(String(seat.personaId))
    const member = {
      personaId: previous?.personaId ?? null,
      draft: draftOf(p, seat, options),
      avatarId: previous && seat.avatarId === seat.svAvatarId ? null : seat.avatarId,
    }
    const fieldDataId = seat.fieldDataId ?? null
    if (fieldDataId !== (previous?.fieldDataId ?? null)) member.fieldData = { fieldDataId }
    return member
  })
  const { personaSetId } = await request('POST', `/project/${p.id}/persona-sets`, {
    body: { sourcePersonaSetId: prep.knownSetId ?? prep.personaSetId, members },
  })
  if (!personaSetId) throw new Error('새 심사위원 구성 ID를 확인할 수 없습니다.')
  if (getProposal(p.id) !== p || p.prep !== prep) return false
  rememberSet(p, personaSetId)
  Object.assign(prep, { panel, progress: null, trackingKey: null, personaSetId, pending: true, failed: null })
  await watchGeneration(p, options)
  if (prep.failed) throw new Error('질문을 만들지 못한 구성입니다. 심사위원 설정을 확인해 주세요.')
  return prep.pending
}

// 생성 완료 후 실제 위원 ID를 가져온 뒤 시작 버튼을 열어 준다.
const selectedPolls = new WeakMap()
export function watchGeneration(p, options, restorePanel = false) {
  const prep = p.prep
  const setId = prep.personaSetId
  const user = store.user
  const attempt = p.analysisAttempt
  const attached = () => !!user && store.user === user && getProposal(p.id) === p &&
    p.analysisAttempt === attempt && p.prep === prep && prep.personaSetId === setId
  selectedPolls.get(p)?.()
  if (!attached()) return

  const controller = new AbortController()
  const { signal } = controller
  let timer
  let tries = 0
  const stop = () => {
    clearTimeout(timer)
    controller.abort()
    unwatch()
    selectedPolls.delete(p)
  }
  const unwatch = watch(attached, current => { if (!current) stop() }, { flush: 'sync' })
  selectedPolls.set(p, stop)
  const tick = async () => {
    if (signal.aborted) return
    try {
      const status = await request('GET', `${setPath(p, setId)}/status`, { signal })
      if (signal.aborted) return
      if (status.generationStatus === 'SUCCEEDED') {
        const savedPanel = await readSavedPanel(p, setId, options, signal)
        if (signal.aborted) return
        Object.assign(prep, { panel: savedPanel, pending: false, progress: 100, knownSetId: setId, knownPanel: savedPanel })
        stop()
        return
      }
      if (status.generationStatus === 'FAILED') {
        if (restorePanel) {
          try {
            const panel = await readSavedPanel(p, setId, options, signal)
            if (!signal.aborted) prep.panel = panel
          } catch { /* 기존 구성으로 편집 가능 */ }
          if (signal.aborted) return
        }
        Object.assign(prep, { pending: false, progress: null, failed: status.errorCode || 'FAILED' })
        stop()
        return
      }
      const stage = 'QUESTION_REGENERATION'
      const previous = { stage, trackingKey: prep.trackingKey, percent: prep.progress }
      const next = { stage, trackingKey: status.trackingKey, percent: pendingPercent(status.progressPercent) }
      const progress = rememberProgress(user.id, p.id, previous, next)
      prep.progress = progress.percent
      prep.trackingKey = progress.trackingKey ?? null
    } catch (e) {
      if (signal.aborted) return
      if ([401, 403, 404].includes(e?.status)) {
        Object.assign(prep, { pending: false, progress: null, failed: 'UNAVAILABLE' })
        stop()
        return
      }
    }
    timer = setTimeout(tick, ++tries > 200 ? 30000 : 3000)
  }
  return tick()
}
