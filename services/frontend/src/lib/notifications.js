import { reactive } from 'vue'
import { notificationStream, request } from './api.js'

const empty = () => ({ items: [], unreadCount: 0, nextCursor: null, connected: false, error: '', loading: false })
export const inbox = reactive(empty())
let session

export function message(n) {
  const project = n.projectTitle || '제안'
  const round = (n.sessionMode === 'REAL' ? '실전' : '연습') + ' ' + n.sessionSeq + '회차'
  return ({
    PROJECT_ANALYSIS_DONE: project + ' 자료 분석이 끝났습니다.',
    PROJECT_ANALYSIS_FAILED: project + ' 자료 분석에 실패했습니다. 실패 상세를 확인해 주세요.',
    QUESTIONS_READY: project + ' 질문을 다 만들었습니다.',
    SESSION_REPORT_READY: project + ' ' + round + ' 결과가 나왔습니다.',
    SESSION_REPORT_FAILED: project + ' ' + round + ' 결과를 만들지 못했습니다.',
  })[n.type] || '새 알림이 있습니다.'
}

export function destination(n) {
  if (n.type === 'SESSION_REPORT_READY') return { name: 'server-report', params: { sessionId: n.sessionId }, ...(n.projectId ? { query: { projectId: n.projectId } } : {}) }
  if (n.type === 'SESSION_REPORT_FAILED') return { name: 'dashboard', params: { id: n.projectId } }
  return { name: 'home', query: { project: n.projectId } }
}

// Keep partial UTF-8 characters and partial lines across network chunks.
export function eventParser(receive) {
  const decoder = new TextDecoder()
  let pending = '', event = '', data = []
  return (chunk) => {
    const lines = (pending + decoder.decode(chunk, { stream: true })).split('\n')
    pending = lines.pop()
    for (const raw of lines) {
      const line = raw.replace(/\r$/, '')
      if (!line) {
        if (event === 'notification' && data.length) {
          let item
          try { item = JSON.parse(data.join('\n')) } catch { /* ignore malformed frame */ }
          if (typeof item?.notificationId === 'string') receive(item)
        }
        event = ''
        data = []
      } else if (line.startsWith('event:')) event = line.slice(6).trim()
      else if (line.startsWith('data:')) data.push(line.slice(5).replace(/^ /, ''))
    }
  }
}

export async function refreshInbox(more = false) {
  const s = session
  if (!s || (more && (!inbox.nextCursor || inbox.loading))) return
  const version = ++s.version
  inbox.loading = true
  const cursor = more ? inbox.nextCursor : ''
  try {
    const page = await request('GET', '/notifications?unread=true&cursor=' + encodeURIComponent(cursor))
    if (s !== session || version !== s.version) return
    const items = more ? [...inbox.items, ...page.items] : page.items
    inbox.items = [...new Map(items.map(n => [n.notificationId, n])).values()]
    inbox.unreadCount = page.unreadCount
    inbox.nextCursor = page.nextCursor
    inbox.error = ''
  } catch (e) {
    if (s === session && version === s.version) inbox.error = e.message
  } finally {
    if (s === session && version === s.version) inbox.loading = false
  }
}

export async function markRead(id) {
  const s = session
  if (!s) return false
  await request(id == null ? 'POST' : 'PATCH', id == null ? '/notifications/read-all' : '/notifications/' + encodeURIComponent(id) + '/read')
  if (session !== s) return false
  s.channel?.postMessage('refresh')
  await refreshInbox()
  return session === s
}

export function startInbox(user, notice, updateProjects) {
  // 새로고침 · 재접속 때 이미 쌓여 있던 알림은 종(목록)에만 두고 화면 아래 알림으로 띄우지 않음
  const s = { version: 0, notice, startedAt: Date.now() }
  session = s
  const doc = globalThis.document
  function onVisibilityChange() {
    if (doc.visibilityState === 'visible') refreshInbox()
  }
  doc?.addEventListener('visibilitychange', onVisibilityChange)
  if (globalThis.BroadcastChannel) {
    s.channel = new BroadcastChannel('ptsd-notifications-' + user)
    s.channel.onmessage = () => refreshInbox()
  }
  async function connect() {
    const controller = new AbortController()
    s.controller = controller
    // Allow two missed 15-second pings plus scheduling jitter.
    const heartbeat = () => {
      clearTimeout(s.idle)
      s.idle = setTimeout(() => controller.abort(), 35000)
    }
    heartbeat()
    try {
      const response = await notificationStream(controller.signal)
      if (session !== s) return
      inbox.connected = true
      refreshInbox()
      const parse = eventParser(n => {
        if (n.readAt || inbox.items.some(item => item.notificationId === n.notificationId)) return
        inbox.items.unshift(n)
        inbox.unreadCount++
        const at = Date.parse(n.createdAt)
        if (!(at < s.startedAt - 60000)) notice(message(n)) // 접속 전에 생긴 알림(스트림이 다시 보내 준 것)은 조용히
        updateProjects()
        if (inbox.loading) refreshInbox()
      })
      const reader = response.body.getReader()
      while (session === s) {
        const { done, value } = await reader.read()
        if (done || session !== s) break
        heartbeat()
        parse(value)
      }
    } catch { /* reconnect and reconcile missed notifications */ }
    finally {
      controller.abort()
      if (session === s) {
        clearTimeout(s.idle)
        inbox.connected = false
        s.retry = setTimeout(connect, 3000)
      }
    }
  }
  refreshInbox()
  connect()
  return () => {
    doc?.removeEventListener('visibilitychange', onVisibilityChange)
    session = null
    s.controller?.abort()
    clearTimeout(s.idle)
    clearTimeout(s.retry)
    s.channel?.close()
    Object.assign(inbox, empty())
  }
}
