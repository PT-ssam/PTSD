// 백엔드 API 공통 클라이언트
// - 주소는 항상 /api (로컬은 vite 프록시, 배포는 같은 도메인의 /api)
// - 응답: { timestamp, status, message, data }. 204는 본문이 없음
// - 액세스 토큰은 메모리에만 보관. 리프레시 토큰은 백엔드가 주는 HttpOnly 쿠키
// - POST · PUT · PATCH · DELETE에는 /user/csrf 로 받은 CSRF 헤더를 붙임
const BASE = '/api'
const FIELD_DATA_LIST_TTL_MS = 60_000

let accessToken = null
let csrf = null // { headerName, token }
let refreshing = null // 동시에 여러 요청이 만료돼도 refresh는 한 번만
const expireHandlers = new Set()
let fieldDataCache = {}

export class ApiError extends Error {
  constructor(status, message, data) {
    super(message)
    this.status = status
    this.data = data
  }
}

// 로그인이 풀렸을 때(리프레시 실패) 알림 받기
export function onExpire(fn) { expireHandlers.add(fn) }
function expire() {
  accessToken = null
  fieldDataCache = {}
  expireHandlers.forEach((fn) => fn())
}

// 액세스 토큰이 만료 · 무효일 때만 refresh 대상. 비밀번호 확인 실패 같은 401은 그대로 보여 줌
// (백엔드 JwtAuthenticationFilter / 인증 필요 응답의 메시지 기준)
const TOKEN_401 = /액세스 토큰|인증이 필요합니다/
const CSRF_403 = /CSRF/

async function loadCsrf() {
  const res = await fetch(`${BASE}/user/csrf`, { credentials: 'include' })
  const json = await res.json().catch(() => null)
  if (!res.ok || !json?.data) throw new ApiError(res.status, json?.message || '보안 토큰을 받지 못했습니다.', null)
  csrf = json.data
}

async function send(method, path, { body, form, auth, signal }) {
  const headers = {}
  const usedToken = auth ? accessToken : null
  if (body !== undefined) headers['Content-Type'] = 'application/json' // FormData는 브라우저가 boundary를 붙이도록 비워 둠
  if (auth && accessToken) headers.Authorization = `Bearer ${accessToken}`
  if (method !== 'GET') {
    if (!csrf) await loadCsrf()
    headers[csrf.headerName] = csrf.token
  }
  let res
  try {
    res = await fetch(BASE + path, {
      method, headers, signal, credentials: 'include',
      body: form || (body !== undefined ? JSON.stringify(body) : undefined),
    })
  } catch {
    signal?.throwIfAborted()
    throw new ApiError(0, '서버에 연결하지 못했습니다. 잠시 뒤 다시 시도해 주세요.', null)
  }
  if (res.status === 204) return { res, data: null, message: '', usedToken }
  const json = await res.json().catch(() => null)
  return { res, data: json?.data ?? null, message: json?.message || '', usedToken }
}

// auth: false → 가입 · 로그인 · refresh · logout 처럼 Bearer를 붙이지 않는 요청
export async function request(method, path, opts = {}) {
  const o = { auth: true, ...opts }
  o.signal?.throwIfAborted()
  const r = await send(method, path, o)
  o.signal?.throwIfAborted()
  if (r.res.status === 403 && CSRF_403.test(r.message) && !o.csrfRetried) {
    csrf = null // CSRF가 맞지 않으면 새로 받아 한 번만 다시
    return request(method, path, { ...o, csrfRetried: true })
  }
  if (r.res.status === 401 && o.auth && r.usedToken && TOKEN_401.test(r.message) && !o.refreshed) {
    // 동시에 만료된 다른 요청이 이미 새 토큰을 받았으면 refresh 없이 그 토큰으로 다시 (refresh는 한 번만)
    if (accessToken && accessToken !== r.usedToken) return request(method, path, { ...o, refreshed: true })
    if (await refreshOnce()) return request(method, path, { ...o, refreshed: true })
    expire()
  }
  if (!r.res.ok) throw new ApiError(r.res.status, r.message || '요청을 처리하지 못했습니다.', r.data)
  return r.data
}

function refreshOnce() {
  refreshing ||= request('POST', '/user/refresh', { auth: false })
    .then((d) => { accessToken = d.accessToken; return true })
    .catch(() => { accessToken = null; return false })
    .finally(() => { setTimeout(() => (refreshing = null)) })
  return refreshing
}

// ───────── 인증 · 내 계정
export const auth = {
  async login(email, password) {
    const d = await request('POST', '/user/login', { auth: false, body: { email, password } })
    accessToken = d.accessToken
    fieldDataCache = {}
  },
  signup: (body) => request('POST', '/user/signup', { auth: false, body }),
  // 새로고침 뒤: CSRF 발급 → refresh(쿠키) → 내 정보
  async restore() {
    csrf = null
    await loadCsrf()
    if (!(await refreshOnce())) return null
    return request('GET', '/user/me')
  },
  me: () => request('GET', '/user/me'),
  updateName: (name) => request('PATCH', '/user/me', { body: { name } }),
  async changePassword(currentPassword, newPassword) {
    await request('PATCH', '/user/me/password', { body: { currentPassword, newPassword } })
    clearAuth()
  },
  async withdraw(currentPassword) {
    await request('DELETE', '/user/me', { body: { currentPassword } })
    clearAuth()
  },
  async logout() {
    try { await request('POST', '/user/logout', { auth: false }) } finally { clearAuth() }
  },
}
// 로그아웃 · 비밀번호 변경 · 탈퇴 뒤에는 토큰과 CSRF를 모두 비움 (다음 로그인 전에 새 CSRF를 받음)
export function clearAuth() {
  accessToken = null
  csrf = null
  fieldDataCache = {}
}

// ───────── 프로젝트 · 파일
// 목록은 복수형 /projects, 생성 · 상세 · 수정 · 파일은 단수형 /project (경로를 통일하면 404)
export const projects = {
  list: signal => request('GET', '/projects', { signal }),
  preparationProgress: (ids, signal) => request('GET', `/projects/preparation-progress?ids=${ids.map(encodeURIComponent).join(',')}`, { signal }),
  detail: (id, signal) => request('GET', `/project/${id}`, { signal }),
  // presentationAt: 시간대가 들어간 ISO 문자열 또는 null
  create: (title, presentationAt) => request('POST', '/project', { body: { title, presentationAt } }),
  // 보낸 항목만 바뀜. presentationAt 를 빼면 유지, null 이면 해제
  update: (id, patch) => request('PATCH', `/project/${id}`, { body: patch }),
  files: (id) => request('GET', `/project/${id}/files`),
  // 보고서 근거의 원문 요소 + 앞뒤 한 요소씩 (fileId · elementId는 보고서 evidence 값 그대로)
  elementContext: (id, fileId, elementId) => request('GET', `/project/${id}/files/${encodeURIComponent(fileId)}/elements/${encodeURIComponent(elementId)}?context=1`),
  // 파일 하나씩. FormData 필드 이름은 file, Content-Type 은 브라우저가 정함(boundary)
  upload(id, fileType, file, retryFileId, analysisAttempt) {
    const form = new FormData()
    form.append('file', file)
    const query = new URLSearchParams()
    if (retryFileId != null) query.set('retryFileId', retryFileId)
    if (analysisAttempt != null) query.set('analysisAttempt', analysisAttempt)
    const suffix = query.size ? `?${query}` : ''
    return request('PUT', `/project/${id}/files/${fileType}${suffix}`, { form })
  },
  // 제안 삭제: 목록에서 숨기고 휴지통에 보관 (되돌리기 가능, 완전 삭제 API는 없음)
  remove: (id) => request('DELETE', `/project/${id}`),
  trash: (page = 0, size = 50) => request('GET', `/projects/trash?page=${page}&size=${size}`),
  restore: (id) => request('POST', `/project/${id}/restore`),
  removeFile: (id, fileId) => request('DELETE', `/project/${id}/files/${fileId}`),
  // 고른 파일이 모두 올라간 뒤. 성공하면 파일 구성이 고정됨
  complete: (id, analysisAttempt) => request('POST', `/project/${id}/complete${analysisAttempt == null ? '' : `?analysisAttempt=${analysisAttempt}`}`),
  retry: (id, analysisAttempt) => request('POST', `/project/${id}/retry`, { body: { analysisAttempt } }),
  repairFiles: (id, analysisAttempt, fileIds) => request('POST', `/project/${id}/repair-files`, { body: { analysisAttempt, fileIds } }),
  sessionScores: (id, mode) => request('GET', `/project/${id}/session-scores${mode ? `?mode=${encodeURIComponent(mode)}` : ''}`),
  dashboardOverview: (id) => request('GET', `/project/${encodeURIComponent(id)}/dashboard-overview`),
}

export const fieldData = {
  list({ refresh = false } = {}) {
    const cache = fieldDataCache
    if (!refresh && cache.list?.expiresAt > Date.now()) return cache.list.request

    // 아직 응답이 없는 일반 조회도 공유한다. 강제 조회나 계정 변경 뒤에는 이전 응답을 캐시에 쓰지 않는다.
    const entry = { expiresAt: Infinity }
    cache.list = entry
    entry.request = request('GET', '/field-data').then(rows => {
      if (cache !== fieldDataCache) throw new ApiError(401, '로그인 상태가 바뀌었습니다.', null)
      if (!Array.isArray(rows)) throw new ApiError(0, '현장데이터 목록을 불러오지 못했습니다.', null)
      entry.expiresAt = Date.now() + FIELD_DATA_LIST_TTL_MS
      return rows
    }).catch(error => {
      if (cache.list === entry) cache.list = null
      throw error
    })
    return entry.request
  },
  detail: (id) => request('GET', `/field-data/${encodeURIComponent(id)}`),
  async create(body) {
    const cache = fieldDataCache
    const result = await request('POST', '/field-data', { body })
    cache.list = null
    return result
  },
  async remove(id) {
    const cache = fieldDataCache
    const result = await request('DELETE', `/field-data/${encodeURIComponent(id)}`)
    cache.list = null
    return result
  },
  async update(id, body) {
    const cache = fieldDataCache
    const data = await request('PATCH', `/field-data/${encodeURIComponent(id)}`, { body })
    cache.list = null
    return data
  },
  async addQuestion(id, body) {
    const cache = fieldDataCache
    const data = await request('POST', `/field-data/${encodeURIComponent(id)}/qa`, { body })
    cache.list = null
    return data
  },
  async updateQuestion(id, questionId, body) {
    const cache = fieldDataCache
    const data = await request('PATCH', `/field-data/${encodeURIComponent(id)}/qa/${encodeURIComponent(questionId)}`, { body })
    cache.list = null
    return data
  },
  async removeQuestion(id, questionId) {
    const cache = fieldDataCache
    await request('DELETE', `/field-data/${encodeURIComponent(id)}/qa/${encodeURIComponent(questionId)}`)
    cache.list = null
  },
  trash(page = 0, size = 50, cursor = null) {
    const query = new URLSearchParams({ page, size })
    if (cursor) {
      query.set('beforeDeletedAt', cursor.deletedAt)
      query.set('beforeId', cursor.fieldDataId)
    }
    return request('GET', `/field-data/trash?${query}`)
  },
  async restore(id) {
    const cache = fieldDataCache
    const result = await request('POST', `/field-data/${encodeURIComponent(id)}/restore`)
    cache.list = null
    return result
  },
}

export function sessionSocketUrl(sessionId, ticket) {
  const url = new URL(BASE + '/ws/sessions/' + encodeURIComponent(sessionId), window.location.origin)
  url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:'
  url.searchParams.set('ticket', ticket)
  return url.toString()
}

export const sessions = {
  connectionConflict: (id, signal) => request('GET', `/sessions/${encodeURIComponent(id)}/connection-conflict`, { signal }),
  cancel: (id) => request('POST', `/sessions/${encodeURIComponent(id)}/cancel`),
  create: (body) => request('POST', '/sessions', { body }),
  ticket: (id) => request('POST', `/ws/sessions/${encodeURIComponent(id)}/ticket`),
  report: (sessionId, signal) => request('GET', `/sessions/${encodeURIComponent(sessionId)}/report`, { signal }),
  async turnAudio(sessionId, turnId, retried = false) {
    const url = `${BASE}/sessions/${encodeURIComponent(sessionId)}/turns/${encodeURIComponent(turnId)}/audio`
    const headers = accessToken ? { Authorization: `Bearer ${accessToken}` } : {}
    const res = await fetch(url, { headers, credentials: 'include' })
    if (res.status === 401 && !retried && (await refreshOnce())) {
      return sessions.turnAudio(sessionId, turnId, true)
    }
    if (res.status === 404) return null
    if (!res.ok) throw new ApiError(res.status, '녹음 파일을 불러오지 못했습니다.', null)
    return res.blob()
  },
}

const bookmarkChangeHandlers = new Set()

async function changeBookmark(method, sessionId, questionRef) {
  const result = await request(method, `/sessions/${encodeURIComponent(sessionId)}/bookmarks/${encodeURIComponent(questionRef)}`)
  bookmarkChangeHandlers.forEach(handler => handler())
  return result
}

const ratingPath = (sessionId) => `/sessions/${encodeURIComponent(sessionId)}/question-ratings`
const ratingWrites = new Map()

function writeRating(method, sessionId, questionRef, body) {
  const path = ratingPath(sessionId)
  const pending = ratingWrites.get(path) || new Set()
  ratingWrites.set(path, pending)
  const write = request(method, `${path}/${encodeURIComponent(questionRef)}`, { body })
  pending.add(write)
  return write.finally(() => {
    pending.delete(write)
    if (!pending.size) ratingWrites.delete(path)
  })
}

export const questionRatings = {
  async list(sessionId, signal) {
    const path = ratingPath(sessionId)
    // A report can reopen while its previous view is still saving.
    const pending = ratingWrites.get(path)
    if (pending) await Promise.allSettled(pending)
    return request('GET', path, { signal })
  },
  save: (sessionId, questionRef, rating) => writeRating('PUT', sessionId, questionRef, { rating }),
  remove: (sessionId, questionRef) => writeRating('DELETE', sessionId, questionRef),
}

export const bookmarks = {
  list: (projectId) => request('GET', `/project/${encodeURIComponent(projectId)}/bookmarks`),
  save: (sessionId, questionRef) => changeBookmark('PUT', sessionId, questionRef),
  remove: (sessionId, questionRef) => changeBookmark('DELETE', sessionId, questionRef),
  onChange(handler) {
    bookmarkChangeHandlers.add(handler)
    return () => bookmarkChangeHandlers.delete(handler)
  },
}

// A stream keeps its response body open, so it cannot use the JSON request helper.
export async function notificationStream(signal) {
  const connect = () => fetch(BASE + '/notifications/stream', {
    signal, credentials: 'include',
    headers: { Accept: 'text/event-stream', Authorization: 'Bearer ' + accessToken },
  })
  const token = accessToken
  let response = await connect()
  if (response.status === 401 && token && !signal.aborted) {
    await response.body?.cancel()
    if (token === accessToken && !(await refreshOnce())) {
      if (!signal.aborted) expire()
      throw new ApiError(401, '로그인이 만료됐습니다.', null)
    }
    signal.throwIfAborted()
    response = await connect()
  }
  if (!response.ok || !response.headers.get('content-type')?.includes('text/event-stream')) {
    await response.body?.cancel()
    throw new Error('알림 연결을 다시 시도합니다.')
  }
  return response
}

export const admin = {
  listUsers: () => request('GET', '/admin/users'),
  createUser: (body) => request('POST', '/admin/users', { body }),
  updateRole: (userId, role) => request('PATCH', `/admin/users/${userId}/role`, { body: { role } }),
  resetPassword: (userId, password) => request('POST', `/admin/users/${userId}/reset-password`, { body: { password } }),
  deleteUser: (userId) => request('DELETE', `/admin/users/${userId}`),
  overview: () => request('GET', '/admin/overview'),
  projects: (limit = 50) => request('GET', `/admin/projects?limit=${limit}`),
}
