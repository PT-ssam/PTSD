// 백엔드 연결 모드: 심사위원 구성 불러오기 · 세부 분야 · 한 번에 저장 · 질문 생성 상태
//   - 구성: 최근에 시작한 회차의 구성(없으면 자료 분석 때 만든 최초 5명)
//   - 세부 분야: 제안마다 다름 (GET /project/{id}/persona-specialties)
//   - 저장: '확인' 한 번에 전체 명단을 보냄 (POST /project/{id}/persona-sets) → 새 구성 ID
//   - 바뀐 위원이 있으면 서버가 질문을 다시 만들고, 상태(GET …/persona-sets/{id}/status)가 끝날 때까지 '질문 생성 중'
import { reactive } from 'vue'
import { request } from './api.js'
import { affinityCodeOf, normalizeSubs } from './panel.js'

// 서버 위원 → 화면 자리. 서버가 정한 성별 · 얼굴(sv*)은 따로 남겨 두고, 바꾸지 않은 위원은 그대로 보냄
export function seatFromServer(m) {
  const list = Array.isArray(m.specialties) && m.specialties.length
    ? m.specialties
    : (m.specialty ? [m.specialty] : [])
  const subs = list.map((s) => s.name).filter(Boolean)
  return {
    id: 'sv' + m.personaId, personaId: m.personaId, name: m.name || '',
    key: m.field?.name || '', sub: subs.join(', '), subs,
    rank: m.position?.name || '',
    stance: m.affinity?.name || '', affinityCode: m.affinity?.code ?? null, avatarId: m.avatarId ?? null, added: false,
    svGenderId: m.gender?.id ?? null, svGenderCode: m.gender?.code ?? null, svAvatarId: m.avatarId ?? null,
  }
}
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
//   knownSetId: 위원 ID를 모두 아는 구성(저장 기준). 저장으로 새로 만든 위원은 ID를 아직 모르므로 다음 저장도 이 구성을 기준으로 보냄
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
  p.prep = { panel: seats(src.personas), progress: 100, personaSetId: src.personaSetId, knownSetId: src.personaSetId, knownPanel: seats(src.personas) }
}

// 세부 분야: 제안별로 받아 둠. specialties[제안 id][분야 이름] = [{ specialtyId, name }]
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
  const available = specialties[p.id]?.[seat.key] || []
  const selectedNames = normalizeSubs(seat)
  const specialtyIds = [...new Set(
    selectedNames
      .map((name) => available.find((s) => s.name === name)?.specialtyId)
      .filter((id) => id != null)
      .map(String),
  )].sort((a, b) => Number(a) - Number(b))
  return {
    name: seat.name || `${seat.key} 위원`,
    positionId: pick(options.positions, (x) => x.name === seat.rank),
    fieldId: pick(options.fields, (x) => x.name === seat.key),
    specialtyId: specialtyIds[0] ?? null,
    specialtyIds,
    genderId: keepGender ? seat.svGenderId : pick(options.genders, (x) => x.code === avatar?.genderCode),
    affinityId: pick(options.affinities, (x) => x.code === affinityCodeOf(seat)),
  }
}

// '확인': 전체 명단을 한 번에 저장. 바뀐 위원이 없으면 서버가 기존 구성 ID를 그대로 돌려줌
//   기준 구성은 위원 ID를 모두 아는 구성(knownSetId). ID를 모르는 위원은 새 위원으로 보냄 → 같은 명단이면 서버가 같은 구성을 돌려줌
export async function saveLivePanel(p, panel, options) {
  if (!options) throw new Error('심사위원 선택지를 불러오지 못했습니다. 잠시 뒤 다시 시도해 주세요.')
  const known = new Set((p.prep.knownPanel || []).map((s) => String(s.personaId)))
  const members = panel.map((seat) => {
    const id = seat.personaId != null && known.has(String(seat.personaId)) ? seat.personaId : null
    return { personaId: id, draft: draftOf(p, seat, options), avatarId: seat.avatarId === seat.svAvatarId && id ? null : seat.avatarId }
  })
  const res = await request('POST', `/project/${p.id}/persona-sets`, { body: { sourcePersonaSetId: p.prep.knownSetId ?? p.prep.personaSetId, members } })
  const setId = res?.personaSetId
  if (!setId) throw new Error('새 심사위원 구성 ID를 확인할 수 없습니다.')
  // 새 구성이어도 얼굴만 바뀐 경우는 질문을 다시 만들지 않음 → 서버 상태로 판단 (끝남 · 작업 기록 없음 = 바로 사용)
  let regen = String(setId) !== String(p.prep.personaSetId)
  if (regen) {
    try {
      const st = await request('GET', `/project/${p.id}/persona-sets/${setId}/status`)
      regen = !!st?.generationStatus && st.generationStatus !== 'SUCCEEDED'
    } catch (e) { if (e?.status === 409) regen = false }
  }
  p.prep = { ...p.prep, panel: panel.map((s) => ({ ...s, added: false })), progress: regen ? 0 : 100, personaSetId: setId, failed: null }
  if (regen) watchGeneration(p)
  return regen
}

// 질문 생성 상태: 끝날 때까지 3초마다(최대 10분). 진행률이 없어서 '질문 생성 중'만 (끝나면 100)
//   409(작업 기록 없음) = 얼굴만 바꾼 구성이라 바로 사용 / 404 · 401 = 멈춤 / FAILED = 실패 표시
export function watchGeneration(p) {
  const setId = p.prep?.personaSetId
  let tries = 0
  const stop = (failed) => { p.prep.progress = 100; p.prep.failed = failed || null }
  const tick = async () => {
    if (p.prep?.personaSetId !== setId) return // 그사이 다시 저장함
    try {
      const st = await request('GET', `/project/${p.id}/persona-sets/${setId}/status`)
      if (st?.generationStatus === 'SUCCEEDED' || !st?.generationStatus) return stop()
      if (st.generationStatus === 'FAILED') return stop(st.errorCode || 'FAILED')
    } catch (e) {
      if (e?.status === 409) return stop()
      if (e?.status === 404 || e?.status === 401 || e?.status === 403) return stop('UNAVAILABLE')
    }
    if (++tries > 200) return stop('TIMEOUT')
    setTimeout(tick, 3000)
  }
  tick()
}
