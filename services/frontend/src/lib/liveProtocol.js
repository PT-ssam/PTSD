// 회차 WebSocket 이벤트 → 화면 상태 (순수 함수. 브라우저 · 네트워크 없이 시험할 수 있게)
//   FE ↔ BE(/api/ws/sessions/{id}?ticket=) ↔ AI(/internal/ws/sessions). BE 는 TEXT · BINARY 를 그대로 중계하고
//   session.pause → session.paused(체크포인트 저장) · session.end → session.ended(평가 등록)만 가로챔
//   봉투: { v: 1, type, seq, ts, data }
//
// phase: connecting → ready → asking(질문 재생) → listening(답변) → thinking(다음 질문 대기) → … → ended
//        paused(BE 가 체크포인트 저장 뒤 연결을 닫음) · closed(예상 못 한 끊김) · error(치명 오류)

export function initialState() {
  return {
    phase: 'connecting', sessionId: null, mode: 'PRACTICE', personas: [], totalMain: 0,
    question: null, // { turnId, questionRef, personaId, kind, questionNo, text, audio }
    asked: [], // 받은 질문 기록(질문 번호 · 종류)
    finals: {}, judgments: {}, followups: 0, notice: null, ended: null, error: null,
    resumedElapsedSec: null,
    utterance: null, // 재생 중인 TTS { utteranceId, turnId, sampleRateHz }
  }
}

const KIND = { MAIN: 'main', FOLLOWUP: 'tail', INTERRUPTION: 'intr', BRIDGE: 'bridge' }
export const kindOf = (q) => KIND[q?.kind] || 'main'

// 받은 질문 수(맞장구 제외): 본 질문 · 꼬리질문 · 끼어들기
export function counts(state) {
  const real = state.asked.filter((q) => q.kind !== 'BRIDGE')
  return {
    q: real.filter((q) => q.kind === 'MAIN').length,
    tail: real.filter((q) => q.kind === 'FOLLOWUP').length,
    intr: real.filter((q) => q.kind === 'INTERRUPTION').length,
    total: real.length,
  }
}

// 상태를 바꾸고, 따라서 할 일(effects)을 돌려줌: { send: [type, data] , listen: bool, stopAudio }
export function applyEvent(state, type, data = {}) {
  const fx = []
  switch (type) {
    case 'session.ready':
      state.phase = 'ready'
      state.sessionId = data.sessionId ?? state.sessionId
      state.mode = data.mode || state.mode
      state.personas = Array.isArray(data.personas) ? data.personas : []
      state.totalMain = data.totalMainQuestions || 0
      break
    case 'question.ask': {
      const q = {
        turnId: data.turnId, questionRef: data.questionRef, personaId: data.personaId == null ? null : String(data.personaId),
        kind: data.kind || 'MAIN', questionNo: data.questionNo, text: data.text || '', audio: data.audio || null,
      }
      state.question = q
      // 이어서 하기 뒤 AI 가 멈췄던 질문을 다시 보내면 한 번만 셈
      if (!state.asked.some((x) => x.turnId === q.turnId)) state.asked.push({ turnId: q.turnId, kind: q.kind, questionNo: q.questionNo })
      state.notice = null
      if (q.audio) {
        state.phase = 'asking'
        state.utterance = { ...q.audio, turnId: q.turnId, sampleRateHz: 24000 }
        fx.push({ listen: false }, { playBegin: state.utterance })
      } else {
        // 음성이 없으면(TTS 실패 · 텍스트 모드) 글자만 보여 주고 바로 답변 받기
        state.phase = 'listening'
        fx.push({ stopAudio: true }, { listen: true })
      }
      break
    }
    case 'tts.start':
      state.utterance = { utteranceId: data.utteranceId, turnId: state.question?.turnId ?? null, sampleRateHz: data.sampleRateHz || 24000 }
      if (state.phase !== 'paused') state.phase = 'asking'
      fx.push({ playBegin: state.utterance })
      break
    case 'tts.end':
      fx.push({ playEnd: { utteranceId: data.utteranceId ?? state.utterance?.utteranceId } })
      break
    case 'transcript.final':
      if (data.turnId) state.finals[data.turnId] = data.text || ''
      break
    case 'turn.end':
      if (!data.turnId || data.turnId === state.question?.turnId) {
        state.phase = 'thinking'
        fx.push({ listen: false })
      }
      break
    case 'judgment.update':
      if (data.questionRef) state.judgments[data.questionRef] = { grade: data.grade, resolution: data.resolution, reason: data.reason }
      break
    case 'followup.added':
      state.followups++
      break
    case 'session.notice':
      state.notice = { code: data.code, remainingSec: data.remainingSec }
      break
    case 'session.paused':
      state.phase = 'paused'
      fx.push({ listen: false }, { stopAudio: true })
      break
    case 'session.resumed':
      state.phase = state.question ? 'thinking' : 'ready'
      state.sessionId = data.sessionId ?? state.sessionId
      state.mode = data.mode || state.mode
      if (Array.isArray(data.personas) && data.personas.length) state.personas = data.personas
      if (data.totalMainQuestions != null) state.totalMain = data.totalMainQuestions
      const askedList = Array.isArray(data.askedTurns) ? data.askedTurns : (Array.isArray(data.asked) ? data.asked : null)
      if (askedList && !state.asked.length) {
        state.asked = askedList.map((x) => ({ turnId: x.turnId, kind: x.kind || 'MAIN', questionNo: x.questionNo }))
      }
      if (typeof data.elapsedSec === 'number') state.resumedElapsedSec = data.elapsedSec
      break
    case 'session.ended':
      state.phase = 'ended'
      state.ended = { reason: data.reason || 'USER', completedTurns: data.completedTurns, mainAsked: data.mainAsked, followupsAsked: data.followupsAsked }
      fx.push({ listen: false }, { stopAudio: true })
      break
    case 'error': {
      const err = { code: data.code || 'INTERNAL', message: data.message || '', fatal: !!data.fatal }
      // 계약에 있지만 지금 AI 가 모르는 보조 메시지(client.ready · playback.done · ping)의 INVALID_EVENT 는 무시
      if (!err.fatal && err.code === 'INVALID_EVENT') break
      state.error = err
      if (err.fatal) {
        state.phase = 'error'
        fx.push({ listen: false }, { stopAudio: true })
      }
      break
    }
    default:
      break // pong · session.snapshot 등은 화면에 쓰지 않음
  }
  return fx
}

// 연결이 닫혔을 때: 정상 종료 · 일시정지가 아니면 이유를 화면 문구로
const CLOSE_TEXT = {
  FIELD_DATA_CHANGED: '현장데이터가 변경됐습니다. 심사위원 구성을 다시 저장해 주세요.',
  SESSION_IN_USE: '현재 회차에 접속할 수 없습니다.',
  AI_CONNECT_RETRY: 'AI 서버에 연결하지 못했습니다. 다시 시도해 주세요.',
  STREAM_FAILED: 'AI 서버와 연결하지 못했습니다.',
  RESUME_TIMEOUT: '이어서 하기 대기 시간이 지났습니다.',
}
export function applyClose(state, code, reason) {
  if (state.phase === 'ended' || state.phase === 'paused') return
  if (state.phase === 'error') return
  state.phase = 'closed'
  state.error = { code: reason || String(code), message: CLOSE_TEXT[reason] || (state.error?.message || '회차 연결이 끊겼습니다.'), fatal: true }
}

export function canRetryBeforeQuestion(state) {
  return state?.phase === 'closed' && !state.question &&
    ['AI_CONNECT_RETRY', 'TICKET_RETRY'].includes(state.error?.code)
}

// FE → AI 봉투
export function envelope(type, data, seq) {
  return JSON.stringify({ v: 1, type, seq, ts: new Date().toISOString(), data: data || {} })
}
