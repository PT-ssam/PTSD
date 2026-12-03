import assert from 'node:assert/strict'
import test from 'node:test'
import { auth, clearAuth, projects, sessions } from '../src/lib/api.js'
import { applyPreparationDetail, loadPreparationDetail, loadProjects, logout, pollHomeProjects, prepStep, retryProposalAnalysis, store } from '../src/lib/store.js'
import { rememberProgress } from '../src/lib/livePreparation.js'
import { prepView } from '../src/lib/prepProgress.js'
import { loadLivePrep, saveLivePanel, watchGeneration } from '../src/lib/livePanel.js'

test('home reentry and detail refresh use the server stage and overall percent', async t => {
  const row = { projectId: 'p1', status: 'PROCESSING' }
  store.user = { id: 'u' }
  t.mock.method(projects, 'list', async () => [row])
  t.mock.method(globalThis, 'setInterval', () => assert.fail('live preparation started an animation timer'))
  for (const [stage, percent, label] of [
    ['FILE_ANALYSIS', 0, '자료 분석 중 0%'],
    ['PERSONA_GENERATION', 5, '심사위원 생성 중 5%'],
    ['QUESTION_GENERATION', 30, '질문 생성 중 30%'],
    ['QUESTION_GENERATION', 75, '질문 생성 중 75%'],
    ['QUESTION_GENERATION', null, '질문 생성 중'],
    ['QUESTION_REGENERATION', 17, '질문 다시 생성 중 17%'],
  ]) {
    if (stage === 'QUESTION_REGENERATION') row.status = 'READY'
    row.preparationProgress = { stage, percent }
    store.proposals = [] // a fresh page has no preceding stage or browser regeneration marker
    assert.equal(await loadProjects(), null)
    const project = store.proposals[0]
    assert.equal(prepView(project).label, label)
    assert.equal(prepStep(project), 'gen')
    applyPreparationDetail(project, { status: 'READY', preparationProgress: { stage: 'READY', percent: 100 } })
    assert.equal(prepView(project), null)
    assert.equal(prepStep(project), 'ready')
    applyPreparationDetail(project, { status: 'FAILED', preparationProgress: null })
    assert.equal(prepView(project), null)
  }
})

function attach(project) {
  store.user ||= { id: 'owner' }
  store.proposals = [project]
  return store.proposals[0]
}

function sessionCache(t) {
  const storage = new Map()
  Object.defineProperty(globalThis, 'sessionStorage', {
    configurable: true, value: { getItem: k => storage.get(k), setItem: (k, v) => storage.set(k, v), removeItem: k => storage.delete(k) },
  })
  t.after(() => { delete globalThis.sessionStorage })
  return storage
}

function localPanelApi(t, status) {
  let next
  t.mock.method(globalThis, 'setTimeout', fn => { next = fn })
  sessionCache(t)
  t.mock.method(globalThis, 'fetch', async (url, opts) => {
    let data
    if (url.endsWith('/user/csrf')) data = { headerName: 'csrf', token: 'test' }
    else if (url.endsWith('/persona-sets') && opts.method === 'POST') data = { personaSetId: 'custom' }
    else if (url.endsWith('/custom/status')) data = status()
    else if (url.endsWith('/custom')) data = { personas: [] }
    else if (url.endsWith('/personas/initial')) data = { personaSetId: 'initial', personas: [] }
    else if (url.endsWith('/persona-options')) data = {}
    else throw new Error(url)
    return Response.json({ data })
  })
  return async () => { const fn = next; next = null; assert.ok(fn); await fn() }
}

test('custom set polling survives timeout, restores on reentry, and unlocks on success', async t => {
  let status = { generationStatus: 'PROCESSING', progressPercent: 36 }
  const poll = localPanelApi(t, () => {
    if (!status) throw new Error('connection timed out')
    return status
  })
  const p = attach({ id: 'p1', live: true, status: 'ready', prep: { personaSetId: 'initial', progress: 100 } })
  assert.equal(await saveLivePanel(p, [], {}), true)
  assert.equal(prepView(p).label, '질문 다시 생성 중 36%')
  status = null
  for (let i = 0; i < 202; i++) await poll()
  assert.equal(p.prep.failed, null)
  assert.equal(prepStep(p), 'gen')

  const reopened = attach({ id: p.id, live: true, status: 'ready' })
  status = { generationStatus: 'PROCESSING', progressPercent: null }
  await loadLivePrep(reopened)
  assert.equal(prepView(reopened).label, '질문 다시 생성 중')
  status.progressPercent = 100
  await poll()
  assert.equal(prepView(reopened).overall, 99)
  status.generationStatus = 'SUCCEEDED'
  await poll()
  assert.equal(reopened.prep.progress, 100)
  assert.equal(reopened.prep.knownSetId, 'custom')
  assert.equal(prepStep(reopened), 'ready')
})

test('failed custom set stays editable without reporting completion', async t => {
  let status = { generationStatus: 'PROCESSING', progressPercent: 75 }
  const poll = localPanelApi(t, () => status)
  const p = attach({ id: 'p', live: true, status: 'ready', prep: { knownSetId: 'initial' } })
  await saveLivePanel(p, [], {})
  status = { generationStatus: 'FAILED', progressPercent: 100, errorCode: 'JOB_FAILED' }
  await poll()
  assert.equal(p.prep.failed, 'JOB_FAILED')
  assert.equal(p.prep.knownSetId, 'initial')
  assert.equal(p.prep.progress, null)
  assert.equal(prepView(p), null)
})

test('same attempt retains confirmed phase and percent across detail, list, and Home polls', async t => {
  store.user = { id: 'u' }
  const original = { stage: 'QUESTION_GENERATION', percent: 68, trackingKey: 'draft:a' }
  const row = { projectId: '1', status: 'PROCESSING', preparationProgress: original }
  t.mock.method(projects, 'list', async () => [row])
  await loadProjects()
  const project = store.proposals[0]
  row.preparationProgress = { ...original, stage: 'PERSONA_GENERATION', percent: 5 }
  applyPreparationDetail(project, row)
  assert.deepEqual(project.preparationProgress, original)
  await loadProjects()
  assert.deepEqual(store.proposals[0].preparationProgress, original)
  t.mock.method(projects, 'preparationProgress', async () => [row])
  row.preparationProgress.percent = null
  await pollHomeProjects(new AbortController().signal)
  assert.deepEqual(project.preparationProgress, original)
  row.preparationProgress.trackingKey = 'draft:b'
  await pollHomeProjects(new AbortController().signal)
  assert.equal(prepView(project).label, '심사위원 생성 중')
})

test('Home batches preparation requests and reconciles only on summary changes', async t => {
  store.user = { id: 'u' }
  const active = { stage: 'QUESTION_GENERATION', percent: 87, trackingKey: 'a' }
  const rows = Array.from({ length: 52 }, (_, i) => ({
    projectId: String(i + 1), status: 'PROCESSING', preparationProgress: active,
  }))
  const list = t.mock.method(projects, 'list', async () => rows)
  await loadProjects()
  const paths = []
  let omit = false
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    assert.ok(options.signal)
    paths.push(url)
    const ids = url.split('=')[1].split(',')
    return Response.json({ data: rows.filter(r => ids.includes(r.projectId) && (!omit || r.projectId !== '52')) })
  })
  const poll = () => pollHomeProjects(new AbortController().signal)
  await poll()
  assert.deepEqual(paths, [rows.slice(0, 50), rows.slice(50, 52)].map(group =>
    '/api/projects/preparation-progress?ids=' + group.map(p => p.projectId).join(',')))
  assert.equal(list.mock.callCount(), 1)
  omit = true
  await poll()
  assert.equal(list.mock.callCount(), 2)
  omit = false
  rows[0] = { ...rows[0], status: 'READY', preparationProgress: { stage: 'READY', percent: 100 } }
  await poll()
  assert.equal(list.mock.callCount(), 3)
  assert.equal(prepStep(store.proposals[0]), 'ready')
  await poll()
  assert.equal(list.mock.callCount(), 3)
})

test('Home polls scoring and question generation together and reloads the list on scoring completion', async t => {
  store.user = { id: 'u' }
  const signal = new AbortController().signal
  const done = { sessionId: 's1', sessionNo: 1, mode: 'REAL' }
  const failed = { sessionId: 's2', sessionNo: 1, mode: 'REAL' }
  let rows = [
    { projectId: '1', status: 'READY', scoringSession: { ...done, progress: null } },
    { projectId: '2', status: 'READY', scoringSession: { ...failed, progress: 0 } },
    { projectId: '3', status: 'PROCESSING', preparationProgress: { stage: 'QUESTION_GENERATION', percent: 75, trackingKey: 'q:1' } },
    { projectId: '4', status: 'READY' },
  ]
  const list = t.mock.method(projects, 'list', async () => rows)
  const batch = t.mock.method(projects, 'preparationProgress', async ids => rows
    .filter(row => ids.includes(row.projectId))
    .map(({ projectId, status, preparationProgress, scoringSession }) => ({
      projectId, status, preparationProgress, scoringSession: scoringSession ?? null,
    })))
  const report = t.mock.method(sessions, 'report', async () => ({ status: 'EVALUATING' }))
  await loadProjects()
  assert.deepEqual(store.proposals.slice(0, 2).map(p => p.scoringSession.progress), [null, 0])

  rows[0] = { ...rows[0], scoringSession: { ...done, progress: 40 } }
  rows[1] = { ...rows[1], scoringSession: { ...failed, progress: 41 } }
  rows[2] = { ...rows[2], preparationProgress: { ...rows[2].preparationProgress, percent: 82 } }
  await pollHomeProjects(signal)
  assert.equal(list.mock.callCount(), 1)
  assert.equal(batch.mock.callCount(), 1)
  assert.deepEqual(batch.mock.calls[0].arguments, [['1', '2', '3'], signal])
  assert.equal(report.mock.callCount(), 0)
  assert.deepEqual(store.proposals.slice(0, 2).map(p => p.scoringSession.progress), [40, 41])
  assert.equal(store.proposals[2].preparationProgress.percent, 82)

  rows[0] = { ...rows[0], scoringSession: null, latestScore: { ...done, average: 8 } }
  rows[1] = { ...rows[1], scoringSession: null }
  await pollHomeProjects(signal)
  assert.equal(list.mock.callCount(), 2)
  assert.equal(list.mock.calls[1].arguments[0], signal)
  assert.deepEqual(store.proposals.slice(0, 2).map(p => p.scoringSession), [null, null])
  assert.equal(store.proposals[0].latestScore.sessionId, done.sessionId)
  assert.equal(store.proposals[1].latestScore, null)

  rows[2] = { ...rows[2], preparationProgress: { ...rows[2].preparationProgress, percent: 87 } }
  await pollHomeProjects(signal)
  assert.equal(list.mock.callCount(), 2)
  assert.deepEqual(batch.mock.calls[2].arguments, [['3'], signal])
  assert.equal(store.proposals[2].preparationProgress.percent, 87)
})

test('Home reloads the scores when a different active round becomes visible', async t => {
  store.user = { id: 'u' }
  const first = { sessionId: 's1', sessionNo: 1, mode: 'REAL', progress: 60 }
  const second = { sessionId: 's2', sessionNo: 2, mode: 'REAL', progress: 35 }
  let row = { projectId: '1', status: 'READY', scoringSession: first }
  const list = t.mock.method(projects, 'list', async () => [row])
  t.mock.method(projects, 'preparationProgress', async () => [row])
  await loadProjects()

  row = { ...row, scoringSession: second, latestScore: { ...first, average: 8 } }
  await pollHomeProjects(new AbortController().signal)
  assert.equal(list.mock.callCount(), 2)
  assert.equal(store.proposals[0].latestScore.sessionId, first.sessionId)
  assert.deepEqual(store.proposals[0].scoringSession, second)
})

test('selected set retains the reported high-water mark only within its tracking key', async t => {
  let status = { generationStatus: 'PENDING', progressPercent: 74, trackingKey: 'q:1' }
  const poll = localPanelApi(t, () => status)
  const p = attach({ id: 'selected', live: true, prep: { personaSetId: 'custom', pending: true } })
  await watchGeneration(p, {})
  for (const progressPercent of [null, 10]) {
    status.progressPercent = progressPercent
    await poll()
    assert.equal(prepView(p).overall, 74)
  }
  status = { ...status, trackingKey: 'q:2', progressPercent: null }
  await poll()
  assert.equal(prepView(p).overall, null)
  store.proposals = []
})

test('removal, replacement and analysis retry abort in-flight status or panel reads', async t => {
  for (const action of ['remove', 'replace', 'set', 'retry']) {
    await t.test(action, async t => {
      const p = attach({ id: 'p', live: true, status: 'failed', analysisAttempt: 1, prep: { personaSetId: 'custom', pending: true } })
      const stalled = Promise.withResolvers()
      let signal
      const fetch = t.mock.method(globalThis, 'fetch', async (url, options) => {
        if (action === 'replace' && url.endsWith('/status')) {
          return Response.json({ data: { generationStatus: 'SUCCEEDED' } })
        }
        signal = options.signal
        stalled.resolve()
        return new Promise((_, reject) => signal.addEventListener('abort', () => reject(signal.reason)))
      })
      const poll = watchGeneration(p, {})
      await stalled.promise
      if (action === 'remove') store.proposals = []
      if (action === 'replace') attach({ id: p.id, live: true })
      if (action === 'set') p.prep = { personaSetId: 'other' }
      if (action === 'retry') {
        const retry = t.mock.method(projects, 'retry', async () => ({ status: 'PROCESSING', analysisAttempt: 4 }))
        t.mock.method(projects, 'list', async () => [{ projectId: p.id, status: 'PROCESSING', analysisAttempt: 4 }])
        await retryProposalAnalysis(p, { projectId: p.id, status: 'FAILED', canRetry: true, analysisAttempt: 3 })
        assert.deepEqual(retry.mock.calls[0].arguments, [p.id, 3])
      }
      assert.equal(signal.aborted, true)
      await poll
      assert.equal(fetch.mock.callCount(), action === 'replace' ? 2 : 1)
    })
  }
})

test('detaching during network backoff clears the scheduled retry', async t => {
  const p = attach({ id: 'p', prep: { personaSetId: 'custom', pending: true } })
  const fetch = t.mock.method(globalThis, 'fetch', async () => { throw new Error('offline') })
  let retry
  const timer = {}
  t.mock.method(globalThis, 'setTimeout', fn => { retry = fn; return timer })
  const clear = t.mock.method(globalThis, 'clearTimeout', () => {})
  await watchGeneration(p, {})
  store.proposals = []
  assert.ok(clear.mock.calls.some(call => call.arguments[0] === timer))
  await retry()
  assert.equal(fetch.mock.callCount(), 1)
})

test('an authenticated status retry uses the same cancellation signal', async t => {
  const p = attach({ id: 'p', prep: { personaSetId: 'custom', pending: true } })
  const retryStarted = Promise.withResolvers()
  let firstSignal
  t.after(clearAuth)
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    if (url.endsWith('/csrf')) return Response.json({ data: { headerName: 'csrf', token: 'test' } })
    if (url.endsWith('/login')) return Response.json({ data: { accessToken: 'old' } })
    if (url.endsWith('/refresh')) return Response.json({ data: { accessToken: 'renewed' } })
    assert.ok(url.endsWith('/custom/status'))
    if (options.headers.Authorization === 'Bearer old') {
      firstSignal = options.signal
      return Response.json({ message: '액세스 토큰' }, { status: 401 })
    }
    assert.equal(options.headers.Authorization, 'Bearer renewed')
    retryStarted.resolve(options.signal)
    return new Promise((_, reject) => options.signal.addEventListener('abort', () => reject(options.signal.reason)))
  })
  await auth.login('user', 'pw')
  const poll = watchGeneration(p, {})
  const retrySignal = await retryStarted.promise
  assert.equal(retrySignal, firstSignal)
  store.proposals = []
  assert.equal(retrySignal.aborted, true)
  await poll
})

test('delayed dashboard response cannot overwrite newer Home snapshots on the same project object', async t => {
  store.user = { id: 'owner' }
  const row = { projectId: '7', status: 'PROCESSING', analysisAttempt: 3 }
  t.mock.method(projects, 'list', async () => [row])
  t.mock.method(projects, 'preparationProgress', async () => [row])
  const signal = new AbortController().signal
  await loadProjects()
  const project = store.proposals[0]
  let pending
  t.mock.method(projects, 'detail', () => pending.promise)
  for (const refreshHome of [loadProjects, () => pollHomeProjects(signal)]) {
    pending = Promise.withResolvers()
    const refresh = loadPreparationDetail(project, signal)
    row.preparationProgress = { stage: 'QUESTION_GENERATION', percent: 82, trackingKey: 'q:2' }
    await refreshHome()
    assert.equal(store.proposals[0], project)
    pending.resolve({ status: 'READY', analysisAttempt: 3, preparationProgress: { stage: 'READY', percent: 100 } })
    await refresh
    assert.equal(project.server, 'PROCESSING')
    assert.deepEqual(project.preparationProgress, row.preparationProgress)
  }
  pending = Promise.withResolvers()
  const fresh = loadPreparationDetail(project, signal)
  pending.resolve({ status: 'READY', preparationProgress: { stage: 'READY', percent: 100 } })
  await fresh
  assert.equal(prepStep(project), 'ready')
})

test('reload restores the initial phase only for the authenticated user, project and attempt', async t => {
  const storage = sessionCache(t)
  store.user = { id: 'u1', email: 'private@example.org', accessToken: 'secret-token' }
  const row = { projectId: '7', status: 'PROCESSING',
    preparationProgress: { stage: 'QUESTION_GENERATION', percent: 74, trackingKey: 'draft:1', debug: 'private-payload' } }
  t.mock.method(projects, 'list', async () => [row])
  const reload = async () => {
    store.proposals = []
    await loadProjects()
    return prepView(store.proposals[0])
  }
  assert.equal((await reload()).overall, 74)
  assert.doesNotMatch(JSON.stringify([...storage]), /private|secret-token/)
  row.preparationProgress = { stage: 'PERSONA_GENERATION', percent: 5, trackingKey: 'draft:1' }
  assert.equal((await reload()).label, '질문 생성 중 74%')
  row.projectId = '8'
  assert.equal((await reload()).overall, 5)
  row.projectId = '7'
  row.preparationProgress.trackingKey = 'draft:2'
  assert.equal((await reload()).overall, 5)
  row.preparationProgress.trackingKey = 'draft:1'
  assert.equal(rememberProgress('u2', '7', null, row.preparationProgress).percent, 5)
  storage.set('other-feature', 'preserve')
  t.mock.method(auth, 'logout', async () => {})
  await logout()
  assert.deepEqual([...storage], [['other-feature', 'preserve']])
  store.user = { id: 'u1' }
  assert.equal((await reload()).overall, 5)
})

test('selected set restores confirmed percent after reload and resets on a new attempt', async t => {
  let status = { generationStatus: 'PENDING', trackingKey: 'question:1', progressPercent: 63 }
  const poll = localPanelApi(t, () => status)
  const fresh = () => attach({ id: '7', live: true, status: 'ready' })
  const project = fresh()
  project.prep = { personaSetId: 'initial', knownSetId: 'initial', progress: 100 }
  await saveLivePanel(project, [], {})
  const reopened = fresh()
  status.progressPercent = null
  await loadLivePrep(reopened)
  assert.equal(reopened.prep.progress, 63)
  status = { ...status, trackingKey: 'question:2' }
  await poll()
  assert.equal(reopened.prep.progress, null)
  store.proposals = []
})

test('session progress history expires after 24 hours without renewal on misses and caps entries', t => {
  sessionCache(t)
  let now = 100000
  t.mock.method(Date, 'now', () => now)
  const read = (key, percent) => rememberProgress('user', 'project', null,
    { stage: 'QUESTION_REGENERATION', percent, trackingKey: String(key) }).percent
  read('expires', 93)
  now += 24 * 3600 * 1000 - 1
  assert.equal(read('expires', null), 93)
  now++
  assert.equal(read('expires', null), null)
  for (let i = 0; i < 129; i++) read(i, 81)
  assert.equal(read(0, null), null)
  assert.equal(read(1, null), 81)
  assert.equal(read(128, null), 81)
})
