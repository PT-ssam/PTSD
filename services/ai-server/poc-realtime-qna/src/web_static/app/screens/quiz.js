// M04 연습 모드 · 개념 타이핑 퀴즈 (점수·콤보·문항 타이머·목숨 3개·진행 막대·결과/오답 복습·부문별 최고 점수)
import { h, locatorLabel, KIND_LABEL } from '../dom.js';
import { icon } from '../components/icons.js';
import { get, post, enc } from '../api.js';
import { modeHeader, loadingBox, errorBox } from './mode-select.js';

const LIVES = 3;
const BASE = 100;
const TIME_BONUS = 50;
const COMBO_STEP = 20;
const COMBO_MAX = 100;

export function scoreFor({ correct, leftSec, limitSec, combo }) {
  if (!correct) return 0;
  const time = limitSec > 0 ? Math.round(TIME_BONUS * Math.max(0, Math.min(1, leftSec / limitSec))) : 0;
  return BASE + time + Math.min(COMBO_MAX, COMBO_STEP * Math.max(0, combo - 1));
}

function shuffle(list) {
  const a = [...list];
  for (let i = a.length - 1; i > 0; i -= 1) { const j = Math.floor(Math.random() * (i + 1)); [a[i], a[j]] = [a[j], a[i]]; }
  return a;
}

function grade(accuracy) {
  if (accuracy >= 0.9) return ['S', '완벽에 가깝습니다'];
  if (accuracy >= 0.75) return ['A', '발표 준비가 잘 되어 있습니다'];
  if (accuracy >= 0.5) return ['B', '틀린 개념만 다시 보면 됩니다'];
  return ['C', '근거 문단을 한 번 더 읽어 보세요'];
}

function sourceBlock(pid, src) {
  if (!src) return null;
  const loc = locatorLabel(src.locator);
  const quote = String(src.quote || '');
  const p = h('p', { class: `qt${quote.length > 160 ? ' clamp' : ''}`, text: `"${quote}"` });
  const more = quote.length > 160 ? h('button', { type: 'button', class: 'qtm', text: '더 보기' }) : null;
  more?.addEventListener('click', () => { const open = p.classList.toggle('clamp') === false; more.textContent = open ? '접기' : '더 보기'; });
  return h('div', { class: 'qzsrc' },
    h('div', { class: 'rfh' }, icon('file', 14), h('b', { text: src.file_name || KIND_LABEL[src.source_type] || '근거' }),
      h('span', { text: [KIND_LABEL[src.source_type] || src.source_type, loc, src.section].filter(Boolean).join(' · ') }),
      src.file_id ? h('button', { type: 'button', class: 'lk', onclick: async () => { const m = await import('./report.js'); m.openEvidenceModal(pid, src, ['퀴즈 근거']); } }, '원본 보기', icon('ext', 13)) : null),
    h('div', { class: 'qtw' }, p, more));
}

export function renderQuiz(main, id, sectionKey) {
  let alive = true;
  let quiz = null;
  let timer = 0;
  let keyHandler = null;
  let token = 0;
  main.append(loadingBox('퀴즈를 준비하고 있습니다'));

  function stopTimer() { cancelAnimationFrame(timer); timer = 0; }
  function setKeys(fn) {
    if (keyHandler) document.removeEventListener('keydown', keyHandler);
    keyHandler = fn;
    if (fn) document.addEventListener('keydown', fn);
  }

  async function load(refresh = false) {
    main.replaceChildren(loadingBox(refresh ? '문항을 새로 만들고 있습니다 (20초 정도 걸립니다)' : '퀴즈를 준비하고 있습니다'));
    const slow = setTimeout(() => {
      const p = main.querySelector('.emp p');
      if (p) p.textContent = '처음 여는 부문이라 근거 문단에서 문항을 만들고 있습니다 (20초 정도 걸립니다)';
    }, 1500);
    try { quiz = await get(`/api/proposals/${enc(id)}/practice/quiz/${enc(sectionKey)}${refresh ? '?refresh=true' : ''}`); }
    catch (ex) { clearTimeout(slow); if (alive) main.replaceChildren(errorBox('퀴즈를 만들지 못했습니다', ex, () => load(refresh))); return; }
    clearTimeout(slow);
    if (!alive) return;
    document.title = `개념 퀴즈 · ${quiz.section.name} · PTSD`;
    intro();
  }

  function head() {
    return modeHeader({ id, title: quiz.title }, `연습 모드 · 개념 퀴즈 · ${quiz.section.name}`,
      [h('a', { class: 'btn', href: `#/p/${enc(id)}/practice` }, '부문 목록')]);
  }

  function intro() {
    setKeys((e) => { if (e.key === 'Enter') { e.preventDefault(); play(); } });
    const kinds = {};
    for (const it of quiz.items) kinds[it.type_label] = (kinds[it.type_label] || 0) + 1;
    const best = quiz.best;
    main.replaceChildren(head(),
      h('div', { class: 'qzwrap' }, h('section', { class: 'card qzintro' },
        h('span', { class: 'empi' }, icon('edit', 28)),
        h('h2', { text: `${quiz.section.name} 개념 퀴즈` }),
        h('p', { class: 'mut', text: '내 RFP·제안서 근거 문단에서 만든 문항입니다. 답을 타이핑하세요. 띄어쓰기·대소문자·작은 오타는 봐줍니다.' }),
        h('div', { class: 'qzrules' },
          h('div', null, h('b', { text: `${quiz.items.length}문항` }), h('small', { text: Object.entries(kinds).map(([k, n]) => `${k} ${n}`).join(' · ') })),
          h('div', null, h('b', null, ...Array.from({ length: LIVES }, () => h('i', { class: 'qzheart on' }))), h('small', { text: '틀리거나 시간이 지나면 하나씩 잃습니다' })),
          h('div', null, h('b', { text: '콤보' }), h('small', { text: '연속 정답이면 추가 점수, 빨리 맞힐수록 시간 보너스' }))),
        best ? h('div', { class: 'okbar', style: 'justify-content:center;margin-top:4px' }, icon('okc', 15), `이 부문 최고 점수 ${Number(best.best_score).toLocaleString('ko-KR')}점 (${best.best_correct}/${best.best_total})`) : null,
        h('div', { style: 'display:flex;gap:8px;justify-content:center;margin-top:18px' },
          h('button', { type: 'button', class: 'btn lg', onclick: () => load(true), title: '문항을 근거 문단에서 다시 만듭니다' }, icon('refresh', 15), '문항 새로 만들기'),
          h('button', { type: 'button', class: 'btn pri lg qzstart', onclick: play }, '시작', icon('right', 16))),
        h('p', { class: 'note2', style: 'margin-top:12px', text: quiz.cached ? '저장된 문항을 불러왔습니다.' : '새로 만든 문항은 저장되어 다음에는 바로 열립니다.' }))));
    main.querySelector('.qzstart')?.focus();
  }

  function play() {
    const my = ++token;
    const g = { items: shuffle(quiz.items), i: 0, score: 0, combo: 0, maxCombo: 0, lives: LIVES, correct: 0, log: [] };
    const hud = {
      prog: h('b', { class: 'qzprog' }), bar: h('i'), lives: h('span', { class: 'qzlives', 'aria-label': '남은 목숨' }),
      score: h('b', { class: 'qzscore' }), combo: h('span', { class: 'qzcombo' }), tbar: h('i'), tleft: h('span', { class: 'qztl' }),
    };
    const stage = h('section', { class: 'card qzcard' });
    main.replaceChildren(head(), h('div', { class: 'qzwrap' },
      h('div', { class: 'qzhud' },
        h('div', { class: 'qzh1' }, hud.prog, h('div', { class: 'pb grow' }, hud.bar), hud.lives),
        h('div', { class: 'qzh2' }, h('span', { class: 'mut', text: '점수' }), hud.score, hud.combo)),
      h('div', { class: 'qztm', role: 'timer' }, hud.tbar, hud.tleft),
      stage));

    function drawHud() {
      hud.prog.textContent = `${Math.min(g.i + 1, g.items.length)} / ${g.items.length}`;
      hud.bar.style.width = `${Math.round((g.i / g.items.length) * 100)}%`;
      hud.lives.replaceChildren(...Array.from({ length: LIVES }, (_, k) => h('i', { class: `qzheart${k < g.lives ? ' on' : ''}` })));
      hud.score.textContent = g.score.toLocaleString('ko-KR');
      hud.combo.className = `qzcombo${g.combo >= 2 ? ' on' : ''}`;
      hud.combo.textContent = g.combo >= 2 ? `${g.combo} 콤보` : '';
    }

    function ask() {
      if (my !== token || !alive) return;
      const it = g.items[g.i];
      drawHud();
      const free = it.answer_format === 'FREE';
      const input = free
        ? h('textarea', { class: 'qzin', rows: 3, maxlength: 600, placeholder: '한두 문장으로 답하세요 (Enter 제출 · Shift+Enter 줄바꿈)', 'aria-label': '답' })
        : h('input', { class: 'qzin', type: 'text', maxlength: 120, placeholder: it.answer_format === 'NUMBER' ? '예: 152량' : '답을 입력하세요', 'aria-label': '답', autocomplete: 'off' });
      const submit = h('button', { type: 'button', class: 'btn pri lg' }, '제출');
      const skip = h('button', { type: 'button', class: 'btn lg' }, '모르겠어요');
      stage.replaceChildren(
        h('div', { class: 'qzqh' }, h('span', { class: 'bdg pri', text: it.type_label }), h('span', { class: 'mut', text: it.hint })),
        h('h2', { class: 'qzq', text: it.question }),
        input,
        h('div', { class: 'qzact' }, skip, submit));
      input.focus();
      const limit = Number(it.time_limit_sec) || 30;
      const started = performance.now();
      let done = false;
      const tick = () => {
        if (done || my !== token || !alive) return;
        const left = Math.max(0, limit - (performance.now() - started) / 1000);
        hud.tbar.style.width = `${(left / limit) * 100}%`;
        hud.tbar.className = left / limit < 0.3 ? 'low' : '';
        hud.tleft.textContent = `${Math.ceil(left)}초`;
        if (left <= 0) { send(true); return; }
        timer = requestAnimationFrame(tick);
      };
      stopTimer();
      timer = requestAnimationFrame(tick);

      async function send(timedOut = false, skipped = false) {
        if (done) return;
        done = true;
        stopTimer();
        const answer = skipped ? '' : input.value;
        const leftSec = Math.max(0, limit - (performance.now() - started) / 1000);
        submit.disabled = true; skip.disabled = true; input.disabled = true;
        submit.replaceChildren(h('i', { class: 'spin', style: 'width:14px;height:14px;border-width:2px' }), '채점 중');
        let res;
        try {
          res = await post(`/api/proposals/${enc(id)}/practice/quiz/${enc(sectionKey)}/grade`, { item_id: it.id, answer, timed_out: timedOut });
        } catch (ex) {
          res = { correct: false, verdict: 'error', verdict_text: `채점하지 못했습니다. ${ex.message}`, expected: '', source: null };
        }
        if (my !== token || !alive) return;
        const correct = !!res.correct;
        g.combo = correct ? g.combo + 1 : 0;
        g.maxCombo = Math.max(g.maxCombo, g.combo);
        const gained = scoreFor({ correct, leftSec, limitSec: limit, combo: g.combo });
        g.score += gained;
        if (correct) g.correct += 1; else g.lives -= 1;
        g.log.push({ item: it, answer, res, gained, timedOut, skipped });
        g.i += 1;
        drawHud();
        feedback(it, answer, res, gained, timedOut);
      }
      submit.addEventListener('click', () => send());
      skip.addEventListener('click', () => send(false, true));
      setKeys((e) => {
        if (e.key !== 'Enter' || e.isComposing || e.keyCode === 229) return;
        if (free && e.shiftKey) return;
        if (document.activeElement === input || document.activeElement === document.body) { e.preventDefault(); send(); }
      });
    }

    function feedback(it, answer, res, gained, timedOut) {
      const ok = !!res.correct;
      const last = g.lives <= 0 || g.i >= g.items.length;
      const next = h('button', { type: 'button', class: 'btn pri lg qznext' }, last ? '결과 보기' : '다음 문제', icon('right', 16));
      next.addEventListener('click', () => (last ? result() : ask()));
      hud.prog.textContent = `${g.i} / ${g.items.length}`;   // answered so far (drawHud shows the next one)
      hud.tleft.textContent = '';
      stage.replaceChildren(...[
        h('div', { class: 'qzqh' }, h('span', { class: 'bdg pri', text: it.type_label }), h('span', { class: 'mut', text: `${g.i} / ${g.items.length}` })),
        h('h2', { class: 'qzq', text: it.question }),
        h('div', { class: `qzv ${ok ? 'ok' : 'bad'}` },
          h('div', { class: 'qzvh' }, icon(ok ? 'okc' : 'warn', 18), h('b', { text: ok ? (res.verdict_text || '정답') : (timedOut ? '시간 초과' : (res.verdict_text || '오답')) }),
            ok ? h('span', { class: 'qzgain', text: `+${gained}` }) : h('span', { class: 'qzgain', text: g.lives > 0 ? `남은 목숨 ${g.lives}` : '목숨을 모두 잃었습니다' })),
          answer ? h('p', null, h('span', { class: 'mut', text: '내 답 ' }), h('span', { text: answer })) : null,
          h('p', null, h('span', { class: 'mut', text: '정답 ' }), h('b', { text: res.expected || '—' })),
          res.explanation ? h('p', { class: 'mut', text: res.explanation }) : null),
        sourceBlock(id, res.source),
        h('div', { class: 'qzact' }, next)].filter(Boolean));
      next.focus();
      setKeys((e) => { if (e.key === 'Enter' && !e.isComposing) { e.preventDefault(); next.click(); } });
    }

    async function result() {
      setKeys(null);
      stopTimer();
      const total = g.items.length;
      const answered = g.log.length;
      const accuracy = total ? g.correct / total : 0;
      const [rank, rankText] = grade(accuracy);
      const bestEl = h('div', { class: 'qzbest' }, h('i', { class: 'spin', style: 'width:14px;height:14px;border-width:2px' }));
      const wrong = g.log.filter((x) => !x.res.correct);
      const unseen = g.items.slice(answered);
      main.replaceChildren(head(), h('div', { class: 'qzwrap' },
        h('section', { class: 'card qzres' },
          h('div', { class: 'qzrank', 'data-rank': rank, text: rank }),
          h('div', { class: 'qzrb' },
            h('small', { class: 'mut', text: g.lives <= 0 && answered < total ? '목숨을 모두 잃어 퀴즈가 끝났습니다' : '퀴즈를 모두 풀었습니다' }),
            h('b', { class: 'qzfinal', text: `${g.score.toLocaleString('ko-KR')}점` }),
            h('p', { text: rankText }),
            bestEl),
          h('div', { class: 'kv qzkv' },
            h('div', null, h('span', { text: '정답' }), h('b', { text: `${g.correct} / ${total}` })),
            h('div', null, h('span', { text: '최대 콤보' }), h('b', { text: `${g.maxCombo}` })),
            h('div', null, h('span', { text: '남은 목숨' }), h('b', { text: `${Math.max(0, g.lives)} / ${LIVES}` })))),
        h('section', { class: 'card', style: 'margin-top:16px' },
          h('div', { class: 'ct' }, h('b', { text: '오답 복습' }), h('span', { text: wrong.length ? `${wrong.length}문항 · 근거 문단과 함께` : '' })),
          ...(wrong.length ? wrong.map((x) => h('div', { class: 'qzrv' },
            h('div', { class: 'qzqh' }, h('span', { class: 'bdg bad', text: x.timedOut ? '시간 초과' : x.skipped ? '모르겠어요' : '오답' }), h('span', { class: 'bdg pri', text: x.item.type_label })),
            h('b', { class: 'qzrq', text: x.item.question }),
            h('p', null, h('span', { class: 'mut', text: '내 답 ' }), h('span', { text: x.answer || '(입력 없음)' }), h('span', { class: 'mut', text: '  →  정답 ' }), h('b', { text: x.res.expected || '—' })),
            x.res.explanation ? h('p', { class: 'mut', text: x.res.explanation }) : null,
            sourceBlock(id, x.res.source)))
            : [h('p', { class: 'mut', text: '틀린 문항이 없습니다.' })]),
          unseen.length ? h('p', { class: 'note2', style: 'margin-top:10px', text: `풀지 못한 문항 ${unseen.length}개는 다시 하기에서 만날 수 있습니다.` }) : null),
        h('div', { class: 'qzact', style: 'margin-top:16px' },
          h('a', { class: 'btn lg', href: `#/p/${enc(id)}/practice` }, '부문 목록'),
          h('button', { type: 'button', class: 'btn lg', onclick: async () => { const d = await get(`/api/proposals/${enc(id)}`); const m = await import('./start.js'); m.openDeviceCheck(d, { mode: 'practice', section_key: sectionKey, section_name: quiz.section.name, mode_label: '연습 모드' }); } }, icon('mic2', 15), '이 부문 음성 연습'),
          h('button', { type: 'button', class: 'btn pri lg', onclick: play }, icon('refresh', 15), '다시 하기'))));
      try {
        const r = await post(`/api/proposals/${enc(id)}/practice/quiz/${enc(sectionKey)}/result`, { score: g.score, correct: g.correct, total, max_combo: g.maxCombo });
        if (!alive) return;
        quiz.best = { best_score: r.best_score, best_correct: r.new_best ? g.correct : quiz.best?.best_correct ?? g.correct, best_total: r.new_best ? total : quiz.best?.best_total ?? total };
        bestEl.replaceChildren(r.new_best
          ? h('span', { class: 'bdg ok' }, icon('okc', 12), r.previous_best === null || r.previous_best === undefined ? '첫 기록입니다' : `최고 점수 경신! (이전 ${Number(r.previous_best).toLocaleString('ko-KR')}점)`)
          : h('span', { class: 'bdg', text: `이 부문 최고 점수 ${Number(r.best_score).toLocaleString('ko-KR')}점` }));
      } catch {
        bestEl.replaceChildren(h('span', { class: 'bdg', text: '최고 점수를 저장하지 못했습니다' }));
      }
    }

    ask();
  }

  load();
  return () => { alive = false; token += 1; stopTimer(); setKeys(null); };
}

