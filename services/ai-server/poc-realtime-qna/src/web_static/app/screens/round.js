// D01 질문 중 · D02 답변 중 · D03 끼어들기 · D04 원래 질문 복귀 · D05 일시정지 · D06 끝내기 확인 · D07 30분 초과 · D08 종료 요약
import { h, mmss, judgeInitial } from '../dom.js';
import { icon } from '../components/icons.js';
import { openModal, confirmModal, toast, closeAllModals } from '../components/modal.js';
import { get, post, postForm, del, enc, IS_MOCK, ApiError } from '../api.js';
import { setActiveRound, activeRound, setReporting, loadProposals } from '../state.js';
import { navigate } from '../layout.js';
import * as voice from '../voice.js';
import { judgeAvatar, logoMark } from '../components/avatar.js';
import { loadRecords, cached as cachedRecords, modeOf, MODE } from '../records.js';
import { historyOf } from './judges.js';

// 테스트용 스위치: true면 '끝내기'(D06)도 지금까지 답변한 질문으로 리포트를 만든다(POST /end, reason='user').
// false로 바꾸면 시안 동작 그대로(DELETE + "이 회차는 기록되지 않고, 리포트도 만들지 않습니다.").
const END_EARLY_MAKES_REPORT = true;

const LV_BARS = 30;
const CAP_KEY = 'ptssam_captions';

export function renderRound(root, pid, rid) {
  const ctx = {
    pid, rid, title: '', roundNo: null, limit: 1800, judges: [], turn: null,
    mode: 'loading', elapsed: 0, paused: false, flow: 0, answerCount: 0, submittedCount: 0,
    captions: false, partial: '', level: 0, answerSec: 0,
    returnInfo: null, // {orig, interruptJudge}
    pendingSubmit: null, error: null, ended: false, summary: null,
  };
  try { ctx.captions = localStorage.getItem(CAP_KEY) === '1'; } catch { /* 무시 */ }
  const player = new voice.Player();
  let rec = null, listener = null, interruptTimer = 0, alive = true;

  // ── 고정 DOM ──
  const titleEl = h('b');
  const rnEl = h('span', { class: 'rn' });
  const recEl = h('span', { class: 'rec', text: '녹음 중' });
  const qnoEl = h('span', { class: 'qno' });
  const tmrSmall = h('small', { text: '남은 시간' });
  const tmrB = h('b', { text: '30:00' });
  const tmrI = h('i', { text: '/ 30:00' });
  const tmr = h('div', { class: 'tmr', role: 'timer', 'aria-label': '남은 시간' }, tmrSmall, tmrB, tmrI);
  const capBtn = h('button', { type: 'button', class: 'sb2', 'aria-pressed': 'false', onclick: () => { ctx.captions = !ctx.captions; try { localStorage.setItem(CAP_KEY, ctx.captions ? '1' : '0'); } catch { /* 무시 */ } draw(); } }, icon('cc'), h('span', { class: 'lbl', text: '자막' }));
  const pauseBtn = h('button', { type: 'button', class: 'sb2', onclick: () => pause() }, icon('pause', 14), h('span', { class: 'lbl', text: '일시정지' }));
  const header = h('header', { class: 'shd' }, logoMark(32), h('span', { class: 'sep' }), titleEl, h('span', { class: 'sep' }), rnEl, recEl,
    h('div', { class: 'shr' }, qnoEl, tmr, capBtn, pauseBtn));
  const tpI = h('i', { style: 'width:0%' });
  const tp = h('div', { class: 'tp', role: 'progressbar', 'aria-label': '진행 시간', 'aria-valuemin': '0', 'aria-valuemax': '100' }, tpI);
  const jury = h('div', { class: 'jury' });
  const over = h('div', { style: 'margin-top:22px', hidden: true }, h('div', { class: 'ovb', role: 'status' }, icon('clock', 16), '30분이 지났습니다. 지금 질문까지만 진행합니다.'));
  const stage = h('div', { class: 'stg', 'aria-live': 'polite' });
  const micBtn = h('button', { type: 'button', class: 'cb ic', onclick: () => onMic() }, icon('mic2', 20));
  const endBtn = h('button', { type: 'button', class: 'cb end', onclick: () => askEnd() }, icon('stop'), '끝내기');
  const simb = h('div', { class: 'simb' }, jury, over, stage);
  const wrap = h('div', { class: 'simw' }, simb, h('div', { class: 'ctl' }, micBtn, endBtn), h('div', { class: 'toasts' }));
  root.replaceChildren(header, tp, wrap);

  // ── 타이머 ──
  let last = performance.now();
  let saveTick = 0;
  const clock = setInterval(() => {
    const now = performance.now();
    const dt = (now - last) / 1000;
    last = now;
    if (!ctx.paused && !ctx.ended && ctx.mode !== 'loading' && ctx.mode !== 'error-start') {
      ctx.elapsed += dt;
      if (ctx.mode === 'answering' && rec) ctx.answerSec = rec.elapsedSec;
      if (++saveTick % 8 === 0) persist();
    }
    drawClock();
  }, 250);
  function persist() {
    if (ctx.ended || !ctx.roundNo) return;
    const prevInfo = activeRound(pid);
    setActiveRound(pid, { ...prevInfo, round_id: rid, round_no: ctx.roundNo, elapsed: Math.round(ctx.elapsed), question_no: ctx.turn?.question_no ?? prevInfo?.question_no ?? null });
  }

  function drawClock() {
    const remain = ctx.limit - ctx.elapsed;
    const isOver = remain < 0;
    tmr.classList.toggle('over', isOver);
    tmrSmall.textContent = isOver ? '시간 초과' : '남은 시간';
    tmrB.textContent = isOver ? `+${mmss(-remain)}` : mmss(Math.ceil(remain));
    tmrI.textContent = `/ ${mmss(ctx.limit)}`;
    tp.classList.toggle('over', isOver);
    const pct = Math.min(100, (ctx.elapsed / ctx.limit) * 100);
    tpI.style.width = `${pct}%`;
    tp.setAttribute('aria-valuenow', String(Math.round(pct)));
    if (over.hidden === isOver) { over.hidden = !isOver; stage.style.marginTop = isOver ? '34px' : ''; }
    if (ctx.mode === 'answering') { const a = stage.querySelector('.atm'); if (a) a.textContent = mmss(ctx.answerSec); }
  }

  const judge = (key) => ctx.judges.find((j) => j.key === key) || { key, name: key || '심사위원', focus: '' };
  const wave = (n, big) => h('span', { class: `wv${big ? ' big' : ''}${ctx.paused ? ' still' : ''}`, 'aria-hidden': 'true' },
    ...Array.from({ length: n }, (_, i) => h('i', { style: `animation-delay:${(i % 8) * 113 + Math.floor(i / 8) * 4}ms` })));

  // 이번 회차의 심사위원 설정: 직책(서버 mode_info.personas) · 얼굴(이 브라우저에 저장한 구성 기록)
  const personaOf = (key) => (ctx.modeInfo?.personas || []).find((x) => x.judge_key === key) || null;
  const usedFaces = Object.fromEntries((historyOf(pid)[0]?.panel || []).map((x) => [x.key, x.face]));
  const faceOf = (key) => usedFaces[key] || '';
  function drawJury() {
    const t = ctx.turn;
    jury.replaceChildren(...ctx.judges.map((j) => {
      let cls = 'jc', st = [];
      if (ctx.mode === 'speaking' && t && t.judge_key === j.key) {
        cls += ' spk';
        st = [wave(7), h('span', { class: 'bdg pri', text: t.kind === 'INTERRUPTION' ? '끼어들기' : t.kind === 'FOLLOWUP' ? '꼬리질문' : '질문 중' })];
      } else if (ctx.mode === 'processing' && ctx.procVisible && t && t.judge_key === j.key) {
        st = [h('span', { class: 'dots3 idle', 'aria-hidden': 'true' }, h('i'), h('i'), h('i'))];
      } else if (ctx.mode === 'return' && ctx.returnInfo) {
        if (j.key === ctx.returnInfo.interruptJudge) { cls += ' done'; st = [icon('check', 13, 2.4), '확인함']; }
        else if (j.key === ctx.returnInfo.orig.judge_key) { cls += ' spk'; st = [wave(7), h('span', { class: 'bdg pri', text: '대기' })]; }
      }
      // 디자인 v2: 반원형 자리(seat) — 일러스트 아바타 + 이름판(plate). 말하는 위원 외에는 흐리게(CSS).
      return h('div', { class: cls, 'aria-current': cls.includes('spk') ? 'true' : null },
        h('div', { class: 'pav' }, judgeAvatar(j.name, { face: faceOf(j.key) }), h('i', { class: 'r1' }), h('i', { class: 'r2' })),
        h('div', { class: 'plate' }, h('b', { text: j.name }), h('small', { text: personaOf(j.key)?.role || j.focus || '' })), h('div', { class: 'jst' }, ...st));
    }));
  }

  function levelBars() {
    const on = Math.round(ctx.level * LV_BARS);
    return h('div', { class: 'lv', 'aria-hidden': 'true' }, ...Array.from({ length: LV_BARS }, (_, i) => h('i', { class: i < on ? 'on' : '' })));
  }

  function drawStage() {
    const t = ctx.turn;
    const nodes = [];
    if (ctx.mode === 'loading') nodes.push(h('i', { class: 'spin' }), h('p', { class: 'hint', text: '질의응답을 준비하고 있습니다' }));
    else if (ctx.mode === 'speaking' && t) {
      nodes.push(h('div', { class: 'stl', text: judge(t.judge_key).name }), wave(36, true));
      if (ctx.captions) nodes.push(h('p', { class: 'cap', text: t.text }));
    } else if (ctx.mode === 'answering') {
      nodes.push(h('div', { class: 'mring' }, icon('mic2', 46, 1.6)), levelBars(), h('div', { class: 'atm', text: mmss(ctx.answerSec) }));
      if (ctx.captions) nodes.push(h('p', { class: `cap${ctx.partial ? '' : ' mut'}`, text: ctx.partial || '듣고 있습니다…' }));
      if (ctx.answerCount < 2) nodes.push(h('p', { class: 'hint', text: '말을 마치면 자동으로 넘어갑니다. 바로 넘기려면 마이크 버튼을 누르세요.' }));
    } else if (ctx.mode === 'text') {
      nodes.push(textFallback());
    } else if (ctx.mode === 'processing') {
      nodes.push(h('span', { class: 'sr', role: 'status', text: '잠시만 기다려 주세요' }));
    } else if (ctx.mode === 'return' && ctx.returnInfo) {
      const o = ctx.returnInfo.orig;
      nodes.push(h('div', { class: 'bk' },
        h('h3', { text: `${judge(o.judge_key).name} 질문 ${o.question_no ?? ''}으로 돌아갑니다` }),
        h('p', { text: '끊긴 답변을 이어서 마무리할지 골라 주세요.' }),
        h('div', { class: 'ma' },
          h('button', { type: 'button', class: 'btn grow lg', onclick: () => chooseReturn('next') }, '다음 질문으로'),
          h('button', { type: 'button', class: 'btn pri grow lg', 'data-autofocus': '', onclick: () => chooseReturn('continue') }, '이어서 답변')),
        h('small', { text: '"이어서 할게요" 또는 "넘어갈게요"라고 말해도 됩니다.' })));
    } else if (ctx.mode === 'error') {
      nodes.push(h('div', { class: 'bk' }, h('h3', { text: '연결에 문제가 생겼습니다' }), h('p', { text: ctx.error?.message || '' }),
        h('div', { class: 'ma' }, h('button', { type: 'button', class: 'btn grow lg', onclick: () => leave('#/') }, '메인으로'),
          ctx.retry ? h('button', { type: 'button', class: 'btn pri grow lg', onclick: () => { const r = ctx.retry; ctx.retry = null; r(); } }, '다시 시도') : null),
        h('small', { text: '답변은 이 화면에 보관되어 있습니다. 다시 시도하면 그대로 보냅니다.' })));
    }
    stage.replaceChildren(...nodes);
  }

  function draw() {
    titleEl.textContent = ctx.title;
    // 11.16 시안: '연습 5회차' — 모드와 모드별 회차 번호(기록을 불러오기 전에는 전체 회차 번호)
    const kind = ctx.modeInfo ? modeOf(ctx.modeInfo) : null;
    const recNo = cachedRecords(pid)?.rounds?.find((x) => String(x.round_id) === String(rid))?.no;
    rnEl.textContent = ctx.roundNo ? `${kind ? `${MODE[kind].label} ` : ''}${recNo || ctx.roundNo}회차` : '';
    recEl.classList.toggle('paused', ctx.paused);
    recEl.textContent = ctx.paused ? '일시정지' : '녹음 중';
    qnoEl.replaceChildren('질문 ', h('b', { text: ctx.turn?.question_no ?? '-' }));
    capBtn.classList.toggle('on', ctx.captions);
    capBtn.setAttribute('aria-pressed', String(ctx.captions));
    micBtn.classList.toggle('on', ctx.mode === 'answering');
    micBtn.disabled = !(ctx.mode === 'speaking' || ctx.mode === 'answering');
    micBtn.setAttribute('aria-label', ctx.mode === 'answering' ? '답변 마치기' : ctx.mode === 'speaking' ? '질문 건너뛰고 바로 답변' : '마이크');
    micBtn.title = micBtn.getAttribute('aria-label');
    pauseBtn.disabled = ctx.ended || ctx.mode === 'loading';
    endBtn.disabled = ctx.ended;
    drawJury(); drawStage(); drawClock();
  }

  // 답변 제출~다음 질문 사이: 문구 없이 조용한 대기(타이머는 계속 흐르고 중복 제출은 막는다).
  function setProcessing(kind) {
    if (ctx.mode !== 'processing') {
      const started = ctx.procStart = performance.now();
      ctx.procVisible = false;
      // 응답이 빠르면(비동기 채점: 다음 turn 즉시 반환) 대기 표시 없이 바로 다음 질문으로 넘어간다.
      setTimeout(() => { if (alive && ctx.mode === 'processing' && ctx.procStart === started) { ctx.procVisible = true; drawJury(); } }, 400);
    }
    ctx.procKind = kind;
    ctx.mode = 'processing';
    draw();
  }

  // ── 흐름 ──
  const stale = (id) => !alive || id !== ctx.flow || ctx.ended;

  async function waitUnpaused(id) {
    while (ctx.paused && !stale(id)) await new Promise((r) => setTimeout(r, 200));
  }

  async function playTurn(turn) {
    const id = ++ctx.flow;
    ctx.turn = turn; ctx.mode = 'speaking'; ctx.partial = '';
    draw();
    persist();
    try {
      const b = await voice.fetchQuestionAudio(turn.text, turn.judge_key, turn.turn_id);
      if (stale(id)) return;
      await waitUnpaused(id);
      if (stale(id)) return;
      const p = player.playBlob(b);
      if (ctx.paused) player.pause();
      await p;
    } catch (e) {
      if (stale(id)) return;
      if (e instanceof ApiError && e.status === 401) return;
      // 음성 생성 실패: 자막을 켜고 읽을 시간만큼 기다린다.
      if (!ctx.captions) { ctx.captions = true; draw(); }
      toast('질문 음성을 만들지 못해 자막으로 보여 드립니다.', { iconName: 'warn' });
      const until = Math.min(12000, 1500 + String(turn.text || '').length * 90);
      let waited = 0;
      while (waited < until && !stale(id) && !ctx.skip) { await new Promise((r) => setTimeout(r, 200)); if (!ctx.paused) waited += 200; }
      ctx.skip = false;
    }
    if (stale(id)) return;
    await waitUnpaused(id);
    if (stale(id)) return;
    startAnswer(id);
  }

  async function startAnswer(id = ++ctx.flow) {
    ctx.mode = 'answering'; ctx.level = 0; ctx.answerSec = 0; ctx.partial = '';
    draw();
    const turn = ctx.turn;
    if (!voice.micSupported) { ctx.mode = 'text'; draw(); return; }
    rec = new voice.AnswerRecorder({
      onLevel: (lvl) => {
        ctx.level = lvl;
        const bars = stage.querySelectorAll('.lv i');
        const on = Math.round(lvl * LV_BARS);
        bars.forEach((b, i) => b.classList.toggle('on', i < on));
      },
      onPartial: (text) => {
        ctx.partial = text;
        const cap = stage.querySelector('.cap');
        if (cap) { cap.textContent = text; cap.classList.remove('mut'); }
      },
    });
    const myRec = rec;
    try { await myRec.start(); }
    catch (e) {
      if (stale(id)) return;
      ctx.mode = 'text';
      ctx.micError = e && e.name === 'NotAllowedError' ? '마이크 권한이 꺼져 있습니다.' : '마이크를 열 수 없습니다.';
      draw();
      return;
    }
    if (ctx.paused) myRec.pause();
    if (turn.kind !== 'INTERRUPTION') startInterruptChecks(id, turn, myRec);
    let result;
    try { result = await myRec.done; }
    catch { return; } // 취소됨
    clearInterval(interruptTimer);
    if (stale(id) || myRec.interrupted) return;
    ctx.answerCount++;
    await submit(id, turn, result);
  }

  function startInterruptChecks(id, turn, myRec) {
    clearInterval(interruptTimer);
    let busy = false;
    interruptTimer = setInterval(async () => {
      if (busy || ctx.paused || stale(id) || myRec.finished || myRec.forcing) return;
      busy = true;
      try {
        // 녹음과 무관하게 비동기로만 돈다. 8초 넘게 걸리면 버리고 다음 주기에 다시 확인한다.
        const ac = new AbortController();
        const to = setTimeout(() => ac.abort(), 8000);
        let res;
        try { res = await post(`/api/rounds/${enc(rid)}/interrupt-check`, { turn_id: turn.turn_id, partial_transcript: myRec.partialText || '', elapsed_sec: Math.round(myRec.elapsedSec * 10) / 10 }, { signal: ac.signal }); }
        finally { clearTimeout(to); }
        if (res && res.interrupt && res.turn && !stale(id) && !myRec.finished && !myRec.forcing) {
          clearInterval(interruptTimer);
          voice.prefetchQuestionAudio(res.turn);
          myRec.interrupted = true;
          const cut = await myRec.cutForInterrupt();
          ctx.answerCount++;
          // 끊긴 답변은 먼저 제출해 두고(순서 보장), 끼어든 위원의 질문을 바로 재생한다.
          ctx.pendingSubmit = sendAnswer(turn, cut).catch((e) => { console.warn('끊긴 답변 제출 실패', e); });
          ctx.returnInfo = { orig: turn, interruptJudge: res.turn.judge_key };
          playTurn({ ...res.turn, question_no: res.turn.question_no ?? turn.question_no });
        }
      } catch { /* 끼어들기 확인 실패는 진행에 영향 없음 */ }
      finally { busy = false; }
    }, 4000);
  }

  async function sendAnswer(turn, result) {
    const fd = new FormData();
    fd.append('turn_id', turn.turn_id);
    fd.append('transcript', result.transcript || '(무응답)');
    fd.append('duration_sec', String(result.duration || 0));
    if (result.blob) fd.append('audio', result.blob, `${turn.turn_id}.webm`);
    const res = await postForm(`/api/rounds/${enc(rid)}/answer`, fd);
    ctx.submittedCount++;
    return res;
  }

  async function submit(id, turn, result) {
    if (ctx.submitting) return; // 중복 제출 방지
    ctx.submitting = true;
    setProcessing('answer');
    let res;
    try {
      if (ctx.pendingSubmit) { await ctx.pendingSubmit; ctx.pendingSubmit = null; }
      res = await sendAnswer(turn, result);
    } catch (e) {
      if (stale(id)) return;
      if (e instanceof ApiError && e.status === 401) return;
      ctx.submitting = false;
      ctx.mode = 'error'; ctx.error = e; ctx.retry = () => submit(++ctx.flow, turn, result);
      draw();
      return;
    } finally { if (ctx.mode !== 'error') ctx.submitting = false; }
    if (stale(id)) return;
    for (const n of res.notices || []) if (typeof n === 'string' && n) toast(n);
    if (turn.kind === 'INTERRUPTION' || res.pending_return) {
      if (!ctx.returnInfo) ctx.returnInfo = { orig: res.pending_return ? { turn_id: res.pending_return.turn_id, judge_key: res.pending_return.judge_key, question_no: res.pending_return.question_no } : turn, interruptJudge: turn.judge_key };
      showReturn(id);
      return;
    }
    next(id, res.turn, res.ended);
  }

  function next(id, turn, ended) {
    voice.prefetchQuestionAudio(turn);
    if (ended || !turn) { endRound('completed'); return; }
    if (ctx.elapsed >= ctx.limit && turn.kind === 'QUESTION') { endRound('timeout'); return; }
    playTurn(turn);
  }

  function showReturn(id) {
    ctx.mode = 'return'; draw();
    listener?.stop();
    if (voice.micSupported) {
      listener = new voice.ChoiceListener((choice) => { if (!stale(id) && ctx.mode === 'return') { toast(choice === 'continue' ? '"이어서 답변"으로 알아들었습니다.' : '"다음 질문으로"로 알아들었습니다.'); chooseReturn(choice); } });
      listener.start().catch(() => {});
    }
  }

  async function chooseReturn(choice) {
    if (ctx.mode !== 'return') return;
    listener?.stop(); listener = null;
    const id = ++ctx.flow;
    const orig = ctx.returnInfo?.orig;
    setProcessing('return');
    let res;
    try { res = await post(`/api/rounds/${enc(rid)}/return`, { choice }); }
    catch (e) {
      if (stale(id)) return;
      ctx.mode = 'error'; ctx.error = e; ctx.retry = () => { ctx.mode = 'return'; draw(); chooseReturn(choice); };
      draw();
      return;
    }
    if (stale(id)) return;
    ctx.returnInfo = null;
    const turn = res.turn || null;
    if (choice === 'continue' && turn && orig && turn.turn_id === orig.turn_id) {
      ctx.turn = { ...orig, ...turn };
      startAnswer(id);
      return;
    }
    next(id, turn, res.ended);
  }

  // ── 버튼 ──
  function onMic() {
    if (ctx.paused) return;
    if (ctx.mode === 'speaking') { ctx.skip = true; player.stop(); }
    else if (ctx.mode === 'answering' && rec && !rec.finished && !rec.forcing) { rec.finishNow(); setProcessing('transcribe'); }
  }

  function setPaused(v) {
    ctx.paused = v;
    if (v) { player.pause(); rec?.pause(); }
    else { player.resume(); rec?.resume(); last = performance.now(); }
    draw();
  }

  async function pause() {
    if (ctx.ended || ctx.paused) return;
    setPaused(true);
    persist();
    const remain = ctx.limit - ctx.elapsed;
    const choice = await confirmModal({
      iconName: 'pause', title: '일시정지했습니다.', raw: true, top: 250,
      kv: [['멈춘 곳', `질문 ${ctx.turn?.question_no ?? '-'}`], [remain < 0 ? '초과 시간' : '남은 시간', remain < 0 ? `+${mmss(-remain)}` : mmss(Math.ceil(remain))]],
      note: ['멈춘 동안에는 시간이 흐르지 않습니다.', '나가도 메인에서 이어서 할 수 있습니다.'],
      cancelText: '나가기', okText: '이어서 진행',
    });
    if (!alive) return;
    if (choice === false) { leave('#/'); return; } // Esc·바깥 클릭은 "이어서 진행"으로 본다
    setPaused(false);
    if (ctx.mode === 'resume-wait') { ctx.mode = 'loading'; resumeFlow(); }
  }

  async function askEnd() {
    if (ctx.ended) return;
    const wasPaused = ctx.paused;
    setPaused(true);
    const qno = ctx.turn?.question_no ?? '-';
    if (ctx.pendingSubmit) { try { await ctx.pendingSubmit; } catch { /* 무시 */ } }
    const answered = ctx.submittedCount;
    const report = END_EARLY_MAKES_REPORT && answered > 0;
    const ok = await confirmModal(!END_EARLY_MAKES_REPORT ? {
      iconName: 'stop', tone: 'red', title: '지금 끝낼까요?',
      lines: [`질문 ${qno}에서 끝내면`, '이 회차는 기록되지 않고, 리포트도 만들지 않습니다.'],
      cancelText: '계속하기', okText: '끝내기', okClass: 'redf', top: 260,
    } : report ? {
      iconName: 'stop', tone: 'red', title: '지금 끝낼까요?',
      lines: [`질문 ${qno}에서 끝냅니다.`, '지금까지 답변한 질문으로 리포트를 만듭니다.'],
      cancelText: '계속하기', okText: '끝내기', okClass: 'redf', top: 260,
    } : {
      iconName: 'stop', tone: 'red', title: '지금 끝낼까요?',
      lines: ['아직 답변한 질문이 없어 리포트를 만들 수 없습니다.', '끝내면 이 회차는 기록되지 않습니다.'],
      cancelText: '계속하기', okText: '기록 지우고 끝내기', okClass: 'redf', top: 260,
    });
    if (!alive) return;
    if (!ok) { if (!wasPaused) setPaused(false); return; }
    if (report) { endRound('user'); return; } // 정상 종료와 같은 흐름: D08 요약 → E01 → F01
    ctx.ended = true; ctx.flow++;
    stopAll();
    try { await del(`/api/rounds/${enc(rid)}`); } catch { /* 이미 없는 회차 */ }
    setActiveRound(pid, null);
    navigate('#/');
    setTimeout(() => toast('회차를 끝냈습니다. 기록과 리포트는 남기지 않았습니다.'), 300); // 메인 화면이 그려진 뒤 표시
  }

  async function endRound(reason) {
    if (ctx.ended) return;
    ctx.ended = true; ctx.flow++;
    stopAll();
    draw();
    const duration = Math.round(ctx.elapsed);
    let res;
    try { res = await post(`/api/rounds/${enc(rid)}/end`, { duration_sec: duration, reason }); }
    catch (e) {
      ctx.ended = false;
      ctx.mode = 'error'; ctx.error = e; ctx.retry = () => endRound(reason);
      draw();
      return;
    }
    setActiveRound(pid, null);
    setReporting(pid, { round_id: rid, progress: 0 });
    loadProposals();
    showSummary(res.summary || {}, duration);
  }

  function showSummary(s, duration) {
    let left = 7;
    const note = h('p', { class: 'note2' });
    const go = () => { clearInterval(cd); m.close(); navigate(`#/p/${enc(pid)}/report/${enc(rid)}`); };
    const setNote = () => { note.textContent = `${left}초 뒤 보고서 생성으로 넘어갑니다.`; };
    setNote();
    const cd = setInterval(() => { left--; if (left <= 0) go(); else setNote(); }, 1000);
    ctx.summaryTimer = cd;
    const m = openModal({
      width: 460, label: '질의응답이 끝났습니다', dismissible: false, top: 220,
      content: () => h('div', { class: 'cm' },
        h('div', { class: 'cmi ok' }, icon('check', 24, 2.4)),
        h('h2', { text: '질의응답이 끝났습니다.' }),
        h('div', { class: 'kv' },
          h('div', null, h('span', { text: '질문' }), h('b', { text: `${s.questions ?? 0}개` })),
          h('div', null, h('span', { text: '꼬리질문' }), h('b', { text: `${s.followups ?? 0}개` })),
          h('div', null, h('span', { text: '끼어들기' }), h('b', { text: `${s.interruptions ?? 0}회` })),
          h('div', null, h('span', { text: '진행 시간' }), h('b', { text: mmss(s.duration_sec ?? duration) }))),
        note,
        h('div', { class: 'ma' }, h('button', { type: 'button', class: 'btn pri grow', onclick: go }, '다음'))),
    });
  }

  function textFallback() {
    const ta = h('textarea', { rows: '5', style: 'width:100%;border:1px solid var(--line2);border-radius:8px;padding:10px 12px;font-size:14px;resize:vertical', placeholder: '답변을 입력해 주세요', 'aria-label': '답변 입력' });
    const btn = h('button', { type: 'button', class: 'btn pri lg', onclick: () => {
      const text = ta.value.trim();
      if (!text) { ta.focus(); return; }
      if (ctx.submitting) return;
      btn.disabled = true;
      ctx.answerCount++;
      submit(++ctx.flow, ctx.turn, { transcript: text, blob: null, duration: Math.round(ctx.answerSec) });
    } }, '답변 제출');
    return h('div', { class: 'bk', style: 'text-align:left' },
      h('h3', { text: ctx.micError || '마이크를 사용할 수 없습니다' }),
      h('p', { text: '브라우저 권한을 확인하거나, 이번 답변은 글로 입력해 주세요.' }),
      h('div', { style: 'margin-top:14px' }, ta), h('div', { class: 'ma' }, h('button', { type: 'button', class: 'btn grow lg', onclick: () => startAnswer() }, '마이크 다시 시도'), btn));
  }

  function stopAll() {
    clearInterval(interruptTimer);
    player.stop();
    rec?.cancel(); rec = null;
    listener?.stop(); listener = null;
    voice.releaseStream();
  }

  function leave(hash) {
    persist();
    ctx.flow++;
    stopAll();
    navigate(hash);
  }

  // ── 시작/재개 ──
  let startInfo = null;
  try { startInfo = JSON.parse(sessionStorage.getItem(`ptssam_round_${rid}`) || 'null'); } catch { startInfo = null; }

  async function init() {
    draw();
    let proposal = null;
    try { proposal = await get(`/api/proposals/${enc(pid)}`); } catch { /* 제목 없이 진행 */ }
    if (!alive) return;
    ctx.title = proposal?.title || startInfo?.proposal_title || '';
    document.title = `${ctx.title} 질의응답 · PTSD`;
    if (startInfo && startInfo.turn) {
      try { sessionStorage.removeItem(`ptssam_round_${rid}`); } catch { /* 무시 */ }
      ctx.roundNo = startInfo.round_no; ctx.limit = startInfo.time_limit_sec || 1800;
      ctx.modeInfo = startInfo.mode_info || null;
      ctx.judges = seatedOnly(startInfo.judges?.length ? startInfo.judges : (proposal?.judges || []), ctx.modeInfo);
      loadRecords(pid, { maxAgeMs: 0 }).then(() => { if (alive) draw(); }).catch(() => {});
      persist();
      playTurn(startInfo.turn);
      return;
    }
    // 새로고침·이어하기: 회차 상태로 복원(사용자 동작이 있어야 소리를 낼 수 있어 일시정지 상태로 시작)
    let r;
    try { r = await get(`/api/rounds/${enc(rid)}`); }
    catch (e) { ctx.mode = 'error'; ctx.error = e; ctx.retry = () => init(); draw(); return; }
    if (!alive) return;
    const st = r.status || r.state?.status;
    if (st && st !== 'IN_PROGRESS') {
      setActiveRound(pid, null);
      if (st === 'REPORTING' || st === 'REPORTED' || st === 'ENDED') { navigate(`#/p/${enc(pid)}/report/${enc(rid)}`); return; }
      ctx.mode = 'error'; ctx.error = new Error('이미 끝난 회차입니다.'); draw(); return;
    }
    const s = r.state || r;
    ctx.roundNo = r.round_no ?? s.round_no;
    ctx.limit = r.time_limit_sec ?? s.time_limit_sec ?? 1800;
    ctx.modeInfo = r.mode_info || null;
    ctx.judges = seatedOnly(r.judges || proposal?.judges || [], ctx.modeInfo);
    loadRecords(pid, { maxAgeMs: 0 }).then(() => { if (alive) draw(); }).catch(() => {});
    const saved = activeRound(pid);
    ctx.elapsed = Number(saved?.round_id === rid ? saved.elapsed : 0) || 0;
    // 우선순위: r.turn(서버가 정한 재개 지점) → 복귀 선택 대기(pending_return, 이때 turn은 null) → 옛 응답 호환(current_turn_id)
    ctx.pendingReturn = r.pending_return || s.pending_return || null;
    let turn = r.turn || null;
    if (!turn && ctx.pendingReturn) {
      const pr = ctx.pendingReturn;
      turn = { turn_id: pr.turn_id, kind: 'QUESTION', judge_key: pr.judge_key, text: '', question_no: pr.question_no };
    }
    if (!turn && !('turn' in r) && Array.isArray(s.turns) && s.current_turn_id) {
      const t = s.turns.find((x) => (x.id || x.turn_id) === s.current_turn_id);
      if (t) turn = { turn_id: t.turn_id || t.id, kind: t.kind, judge_key: t.judge_key, text: t.text, question_no: t.question_no ?? s.counts?.questions };
    }
    ctx.resumeTurn = turn;
    ctx.submittedCount = Array.isArray(s.turns) ? s.turns.filter((x) => x && x.answer && (x.answer.transcript || x.answer.audio_file)).length : (Number(s.counts?.answered) || Number(s.counts?.questions) || 0);
    if (!turn) { ctx.mode = 'error'; ctx.error = new Error('이어갈 질문을 찾지 못했습니다.'); draw(); return; }
    ctx.turn = turn;
    ctx.mode = 'resume-wait';
    draw();
    pause();
  }
  function resumeFlow() {
    if (ctx.pendingReturn) {
      ctx.returnInfo = { orig: { turn_id: ctx.pendingReturn.turn_id || ctx.turn.turn_id, judge_key: ctx.pendingReturn.judge_key || ctx.turn.judge_key, question_no: ctx.pendingReturn.question_no ?? ctx.turn.question_no }, interruptJudge: ctx.pendingReturn.interruption_judge_key || null };
      showReturn(++ctx.flow);
    } else playTurn(ctx.resumeTurn);
  }

  // ── 목업 전용: 화면 상태 강제(스크린샷 비교용) ──
  if (IS_MOCK) {
    window.__pt = window.__pt || {};
    window.__pt.sim = (name, o = {}) => {
      ctx.flow++; stopAll(); closeAllModals();
      ctx.ended = false; ctx.paused = false;
      ctx.elapsed = o.elapsed ?? 372; ctx.level = o.level ?? 17 / 30; ctx.answerSec = o.answerSec ?? 21; ctx.answerCount = 5; ctx.submittedCount = o.submitted ?? 2;
      const q = (no, key, kind = 'QUESTION', text = '질문') => ({ turn_id: `dbg${no}${kind}`, kind, judge_key: key, text, question_no: no });
      const map = {
        D01: () => { ctx.turn = q(o.no ?? 3, o.judge ?? 'J3', o.kind ?? 'QUESTION', o.text ?? '질문'); ctx.mode = 'speaking'; },
        D02: () => { ctx.turn = q(3, 'J3'); ctx.mode = 'answering'; },
        D03: () => { ctx.turn = q(o.no ?? 3, o.judge ?? 'J1', 'INTERRUPTION', o.text ?? '질문'); ctx.mode = 'speaking'; },
        D04: () => { const ij = o.judge ?? 'J1', oj = o.orig ?? 'J3'; ctx.turn = q(o.no ?? 3, ij, 'INTERRUPTION'); ctx.returnInfo = { orig: q(o.no ?? 3, oj), interruptJudge: ij }; ctx.mode = 'return'; },
        D05: () => { ctx.turn = q(3, 'J3'); ctx.mode = 'speaking'; setTimeout(() => pause()); },
        D06: () => { ctx.turn = q(3, 'J3'); ctx.mode = 'answering'; setTimeout(() => askEnd()); },
        PROC: () => { ctx.turn = q(3, 'J3'); ctx.procKind = 'answer'; ctx.procStart = performance.now() - (o.procSec ?? 2) * 1000; ctx.mode = 'processing'; ctx.procVisible = true; },
        D07: () => { ctx.turn = q(9, 'J2'); ctx.elapsed = 1872; ctx.mode = 'answering'; },
        D08: () => { ctx.turn = q(9, 'J2'); ctx.elapsed = 1872; ctx.mode = 'idle'; ctx.ended = true; setTimeout(() => showSummary({ questions: 9, followups: 5, interruptions: 2, duration_sec: 1872 }, 1872)); },
      };
      (map[name] || map.D01)();
      draw();
    };
  }

  init();

  return () => {
    alive = false;
    clearInterval(clock);
    clearInterval(ctx.summaryTimer);
    if (!ctx.ended) persist();
    ctx.flow++;
    stopAll();
  };
}

// 11.18 시안: 심사위원 설정에서 뺀 위원은 자리에도 앉지 않는다(서버 mode_info.seated = 앉힌 위원 키)
function seatedOnly(judges, modeInfo) {
  const seated = Array.isArray(modeInfo?.seated) && modeInfo.seated.length ? new Set(modeInfo.seated) : null;
  return seated ? judges.filter((j) => seated.has(j.key)) : judges;
}
