<!-- 첫 화면 이야기 (로그인 전, 앱을 열 때): 마스코트가 P 발표 → T 연습 → S 모의 심사 → D 복기를 차례로 겪고,
     마지막에 네 칸이 함께 켜지며 빛이 한 번 훑고 지나간 뒤, 칸들이 사라지고 같은 자리에 큰 'PTSD' 글자가 떠오르고 로그인 카드로 넘어감.
     남색 배경 위 밝은(유리) 마스코트로 고정 — 라이트 · 다크 설정과 상관없음. 누르면 건너뜀(AuthCard에서 처리)
     부드럽게: 장면은 앞 장면이 왼쪽으로 빠진 뒤 다음 장면이 오른쪽에서 들어옴. 마스코트는 늘 둥실 떠 있고(끊기지 않게) 장면 동작은 기울기 · 입 · 말풍선으로만 -->
<template>
  <div class="ai" :class="'s' + stage" aria-hidden="true">
    <div class="ai-stage">
      <div class="ai-me">
        <div class="ai-body" :class="{ lean: stage === 2, hop: stage === 4 }">
          <!-- 발표: 말소리 물결 -->
          <svg class="wave" :class="{ on: stage === 0 }" viewBox="0 0 40 60"><path v-for="k in 3" :key="k" :d="`M${6 + k * 9} ${30 - k * 9} Q${14 + k * 11} 30 ${6 + k * 9} ${30 + k * 9}`" :style="{ animationDelay: k * 0.18 + 's' }" /></svg>
          <span class="ai-say" :class="{ on: stage === 2 }">!</span>
          <!-- 복기: 마스코트 둘레로 피드백 메모가 차례로 붙음 -->
          <span v-for="(f, i) in NOTES" :key="f.t" class="fb" :class="[f.k, { on: stage === 3 }]" :style="{ left: f.x + 'px', top: f.y + 'px', transitionDelay: stage === 3 ? 0.55 + i * 0.3 + 's' : '0s' }"><b>{{ f.i }}</b>{{ f.t }}</span>
          <MascotMark :size="152" glass d3 :mood="stage === 0 ? 'talk' : stage === 2 ? 'peek' : undefined" />
        </div>
      </div>

      <svg class="ai-prop" viewBox="0 0 300 220">
        <!-- P 발표: 화면(스크린)에 막대가 차오르고 레이저 점이 막대를 짚음 -->
        <g class="sc board" :class="{ on: stage === 0, past: stage > 0 }">
          <rect x="20" y="16" width="260" height="150" rx="14" class="glassbox" />
          <rect x="42" y="38" width="110" height="9" rx="4.5" class="lav" />
          <rect x="42" y="54" width="70" height="6" rx="3" class="dim" />
          <rect v-for="(h, i) in [38, 60, 48, 84]" :key="i" :x="160 + i * 26" :y="150 - h" width="16" :height="h" rx="4" class="bar" :style="{ transitionDelay: 0.4 + i * 0.15 + 's' }" />
          <circle r="4.5" class="laser" />
          <path d="M150 166 V196 M126 198 H174" class="stand" />
        </g>
        <!-- T 연습: 다시 하기 고리가 돌고 횟수가 올라감, 아래 점수 점이 하나씩 켜짐 -->
        <g class="sc train" :class="{ on: stage === 1, past: stage > 1 }">
          <g class="loop"><circle cx="150" cy="92" r="58" class="ring" /><path d="M150 34 l12 -8 v16z" class="lav" /></g>
          <text x="150" y="100" text-anchor="middle" class="rep">{{ rep }}회</text>
          <text x="150" y="122" text-anchor="middle" class="rep-s">연습</text>
          <polyline points="88,206 128,196 170,184 212,170" class="spark" />
          <circle v-for="(p, i) in [[88, 206], [128, 196], [170, 184], [212, 170]]" :key="i" :cx="p[0]" :cy="p[1]" r="4" class="spk" :class="{ on: rep > i }" />
        </g>
        <!-- S 모의 심사: 위원 3명, 머리 위로 물음표 말풍선이 차례로 -->
        <g class="sc judges" :class="{ on: stage === 2, past: stage > 2 }">
          <g v-for="(x, i) in [70, 150, 230]" :key="x">
            <circle :cx="x" cy="104" r="18" class="jd" />
            <path :d="`M${x - 31} 166 Q${x - 31} 130 ${x} 130 Q${x + 31} 130 ${x + 31} 166Z`" class="jd" />
            <g class="qb" :style="{ transitionDelay: 0.45 + i * 0.3 + 's', transformOrigin: `${x}px 76px` }">
              <path :d="`M${x - 16} 44 h32 a8 8 0 0 1 8 8 v12 a8 8 0 0 1 -8 8 h-12 l-4 6 l-4 -6 h-12 a8 8 0 0 1 -8 -8 v-12 a8 8 0 0 1 8 -8z`" class="qbox" />
              <text :x="x" y="64" text-anchor="middle" class="qt">?</text>
            </g>
          </g>
          <rect x="16" y="164" width="268" height="10" rx="5" class="lav" opacity=".55" />
        </g>
        <!-- D 복기: 보고서 종이에 지표 막대 · 점수 -->
        <g class="sc report" :class="{ on: stage === 3, past: stage > 3 }">
          <rect x="66" y="8" width="168" height="200" rx="14" class="paper" />
          <rect x="88" y="30" width="62" height="9" rx="4.5" class="ink" />
          <text x="212" y="46" text-anchor="end" class="score">8.6</text>
          <g v-for="(w, i) in [96, 78, 108, 88]" :key="i">
            <rect x="88" :y="70 + i * 30" width="30" height="7" rx="3.5" class="ink2" />
            <rect x="88" :y="82 + i * 30" width="124" height="7" rx="3.5" class="track" />
            <rect x="88" :y="82 + i * 30" :width="w" height="7" rx="3.5" class="fill" :style="{ transitionDelay: 0.45 + i * 0.15 + 's' }" />
          </g>
        </g>
      </svg>
    </div>

    <!-- 단계: P 발표 · T 연습 · S 모의 심사 · D 복기 (예전 첫 화면의 선 아이콘).
         마무리 ① 네 칸이 함께 켜지고 빛이 훑고 지나감(stage 4) ② 칸들이 스르르 사라지며 같은 자리에 큰 PTSD 글자가 차례로 떠오름(stage 5)
         (글자 크기 · 칸 너비를 직접 바꾸면 매 프레임 배치를 다시 계산해 덜컥거림 → 투명도 · 위치만 바꿈) -->
    <div class="ai-foot">
      <ol class="ai-steps" :class="{ all: stage >= 4, gone: stage === 5 }">
        <li v-for="(s, i) in STEPS" :key="s.k" :class="{ on: i === stage, done: i < stage }">
          <svg viewBox="0 0 24 24"><path v-for="d in s.icon" :key="d" :d="d" /></svg><b>{{ s.k }}</b><span class="ko">{{ s.ko }}</span>
        </li>
        <i class="shine" />
      </ol>
      <div class="ai-word" :class="{ on: stage === 5 }"><span v-for="(s, i) in STEPS" :key="s.k" :style="{ transitionDelay: 0.2 + i * 0.09 + 's' }">{{ s.k }}</span></div>
      <p class="ai-sub" :class="{ on: stage === 5 }"><em>P</em>resentation <em>T</em>raining <em>S</em>imulation &amp; <em>D</em>ebriefing</p>
    </div>
  </div>
</template>

<script setup>
import { onBeforeUnmount, onMounted, ref } from 'vue'
import MascotMark from './MascotMark.vue'

const emit = defineEmits(['done'])
// 예전 첫 화면(SplashView)과 같은 글자 · 뜻 · 선 아이콘
const STEPS = [
  { k: 'P', ko: '발표', icon: ['M3 4.5h18v11.5H3z', 'M8 20h8', 'M12 16v4', 'M7 12.5l3-3 2.5 2 4.5-4.5'] },
  { k: 'T', ko: '연습', icon: ['M20 12a8 8 0 1 1-2.3-5.6', 'M20 4.5v3.9h-3.9', 'M10 9.5l4 2.5-4 2.5z'] },
  { k: 'S', ko: '모의 심사', icon: ['M3.5 4.5h11v7.5H8l-3.5 3v-3h-1z', 'M14.5 9h6v7.5h-1v3l-3-3H10v-3'] },
  { k: 'D', ko: '복기', icon: ['M6 3h9l4 4v14H6z', 'M15 3v4h4', 'M9.5 17v-3', 'M12.5 17v-6', 'M15.5 17v-4'] },
]
// 복기 메모: 마스코트 기준 자리(px)
const NOTES = [
  { t: '근거 보강', i: '!', k: 'warn', x: -136, y: 10 },
  { t: '논리 흐름', i: '✓', k: 'good', x: 108, y: -16 },
  { t: '설득력', i: '▲', k: 'up', x: -112, y: 110 },
]
// 장면 바뀌는 시각(ms): P 0 · T 1.9 · S 3.8 · D 5.7 · 네 칸 켜짐 7.6 · PTSD 글자 9.0 · 로그인 카드 10.9
const AT = [1550, 3100, 4650, 6200, 7350] // 11/30: 처음 길이(10.9초)를 모든 단계에서 같은 비율(약 0.82배)로 줄임. 마지막 PTSD도 충분히 보고 넘어가게
const END = 8950
const stage = ref(0)
const rep = ref(1)
const timers = []
onMounted(() => {
  AT.forEach((t, i) => timers.push(setTimeout(() => { stage.value = i + 1 }, t)))
  // 연습 횟수: 1회 → 2회 → 3회 → 4회
  ;[2050, 2450, 2850].forEach((t) => timers.push(setTimeout(() => { rep.value++ }, t)))
  timers.push(setTimeout(() => emit('done'), END))
})
onBeforeUnmount(() => timers.forEach(clearTimeout))
</script>

<style scoped>
/* 가로 · 세로 가운데: 마스코트+그림 / 단계 / 풀이 문구를 한 묶음으로 */
.ai { position: absolute; inset: 0; z-index: 4; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 48px; cursor: pointer }
.ai-stage { display: flex; align-items: center; gap: 44px; height: 264px }
.ai-prop { transition: opacity .45s }
.ai-prop { width: 360px; height: 264px; overflow: visible; flex: none }
/* 마무리: 그림은 사라지고 마스코트가 가운데로 미끄러짐. 배치는 그대로 두고 위치만 옮김(덜컥거리지 않게)
   옮길 거리 = (그림 너비 360 + 사이 44) / 2 */
.s4 .ai-prop, .s5 .ai-prop { opacity: 0 }
.s4 .ai-me, .s5 .ai-me { translate: 202px 0 }
/* 마무리: 마스코트 아래 빈자리(그림 칸 높이 때문)를 없애려고 단계 · 글자 묶음을 위로(마스코트와 PTSD 사이를 좁게),
   마스코트는 살짝 아래로 → 마스코트 + PTSD + 풀이 문구 묶음이 세로 가운데 */
.ai-stage, .ai-foot { transition: translate .9s cubic-bezier(.65, 0, .35, 1) }
.s4 .ai-stage, .s5 .ai-stage { translate: 0 -1px }
.s4 .ai-foot, .s5 .ai-foot { translate: 0 -84px }

/* 마스코트: 늘 둥실 (장면이 바뀌어도 움직임이 끊기지 않음) */
.ai-me { position: relative; animation: float 2.6s ease-in-out infinite alternate; transition: translate .9s cubic-bezier(.65, 0, .35, 1); will-change: transform }
@keyframes float { from { transform: translateY(-5px) } to { transform: translateY(5px) } }
.ai-body { position: relative; transition: transform .6s cubic-bezier(.3, 1.3, .5, 1) }
.ai-body.lean { transform: rotate(5deg) translateX(4px) } /* 모의 심사: 위원 쪽으로 몸을 기울임 */
.ai-body.hop { animation: hop .7s cubic-bezier(.3, 1.5, .5, 1) .75s 1 }
@keyframes hop { 45% { transform: translateY(-24px) scale(1.04) } }
.wave { position: absolute; top: 46px; right: -46px; width: 38px; height: 58px; overflow: visible; opacity: 0; transition: opacity .4s }
.wave.on { opacity: 1; transition-delay: .3s }
.wave path { fill: none; stroke: #c9b8ff; stroke-width: 3; stroke-linecap: round; animation: wv 1s ease-in-out infinite }
@keyframes wv { 0%, 100% { opacity: .15 } 50% { opacity: 1 } }
.ai-say { position: absolute; top: -8px; right: -18px; width: 34px; height: 34px; border-radius: 50%; background: #fff; color: #5b2ee6; font: 900 20px/34px Pretendard, sans-serif; text-align: center;
  opacity: 0; transform: scale(.4); transition: opacity .3s, transform .4s cubic-bezier(.3, 1.6, .5, 1) }
.ai-say.on { opacity: 1; transform: none; transition-delay: 1.3s }
/* 복기 메모 */
.fb { position: absolute; z-index: 1; display: inline-flex; align-items: center; gap: 7px; padding: 7px 13px 7px 8px; border-radius: 18px; white-space: nowrap; background: #fff; color: #1f1b2e; font: 700 14px Pretendard, sans-serif; box-shadow: 0 8px 18px -6px rgba(10, 4, 40, .5);
  opacity: 0; transform: scale(.6) translateY(8px); transition: opacity .35s, transform .45s cubic-bezier(.3, 1.5, .5, 1) }
.fb.on { opacity: 1; transform: none }
.fb b { width: 20px; height: 20px; border-radius: 50%; display: inline-flex; align-items: center; justify-content: center; font-size: 12px; color: #fff }
.fb.warn b { background: #f0a43a } .fb.good b { background: #2fc690 } .fb.up b { background: #5b2ee6 }

/* 장면 넘김: 앞 장면은 왼쪽으로 빠지고(0.4초), 다음 장면은 그 뒤 오른쪽에서 들어옴 */
.sc { opacity: 0; transform: translateX(24px); transition: opacity .4s ease-in, transform .45s ease-in }
.sc.past { transform: translateX(-24px) }
.sc.on { opacity: 1; transform: none; transition: opacity .5s ease-out .35s, transform .6s cubic-bezier(.2, .7, .2, 1) .35s }
.glassbox { fill: rgba(255, 255, 255, .07); stroke: rgba(255, 255, 255, .35); stroke-width: 1.5 }
.lav { fill: #c9b8ff } .dim { fill: rgba(255, 255, 255, .25) }
.stand { stroke: rgba(255, 255, 255, .35); stroke-width: 3; stroke-linecap: round; fill: none }
.bar { fill: #c9b8ff; transform-box: fill-box; transform-origin: bottom; transform: scaleY(0); transition: transform .6s cubic-bezier(.2, .7, .2, 1) }
.board.on .bar { transform: none }
/* 레이저 점: 막대를 차례로 짚음 */
.laser { fill: #ff6b8b; opacity: 0 }
.board.on .laser { animation: laser 1.3s ease-in-out .6s both }
@keyframes laser { 0% { opacity: 0; transform: translate(168px, 100px) } 15% { opacity: 1 } 40% { transform: translate(194px, 82px) } 70% { transform: translate(220px, 94px) } 100% { opacity: 1; transform: translate(246px, 58px) } }

.ring { fill: none; stroke: #c9b8ff; stroke-width: 3; stroke-dasharray: 300 64; stroke-linecap: round }
.loop { transform-origin: 150px 92px; animation: spin 1.4s linear infinite }
@keyframes spin { to { transform: rotate(360deg) } }
.rep { font: 900 30px Pretendard, sans-serif; fill: #fff } .rep-s { font: 700 12px Pretendard, sans-serif; fill: #c9b8ff }
.spark { fill: none; stroke: rgba(201, 184, 255, .5); stroke-width: 2; stroke-dasharray: 4 4 }
.spk { fill: rgba(201, 184, 255, .25); transition: fill .3s, r .3s } .spk.on { fill: #2fc690; r: 5 }

.jd { fill: rgba(201, 184, 255, .18); stroke: #c9b8ff; stroke-width: 1.6 }
.qb { opacity: 0; transform: scale(.3); transition: opacity .2s, transform .35s cubic-bezier(.3, 1.6, .5, 1) }
.judges.on .qb { opacity: 1; transform: none }
.qbox { fill: #fff } .qt { font: 900 17px Pretendard, sans-serif; fill: #5b2ee6 }

.paper { fill: #fff; filter: drop-shadow(0 14px 24px rgba(10, 4, 40, .35)) }
.ink { fill: #1f1b2e } .ink2 { fill: #cfc9e4 } .track { fill: #eeebf7 }
.score { font: 900 24px Pretendard, sans-serif; fill: #5b2ee6 }
.fill { fill: #5b2ee6; transform-box: fill-box; transform-origin: left; transform: scaleX(0); transition: transform .6s cubic-bezier(.2, .7, .2, 1) }
.report.on .fill { transform: none }

/* 단계 표시 */
.ai-foot { position: relative; display: flex; flex-direction: column; align-items: center; gap: 30px }
.ai-steps { position: relative; display: flex; gap: 12px; margin: 0; padding: 0; list-style: none }
.ai-steps li { display: flex; align-items: center; gap: 7px; padding: 8px 17px 8px 13px; border-radius: 20px; font: 700 15.5px Pretendard, sans-serif; color: rgba(255, 255, 255, .38); background: rgba(255, 255, 255, .05);
  transition: color .5s, background .5s, box-shadow .5s }
.ai-steps li svg { width: 19px; height: 19px; flex: none; fill: none; stroke: currentColor; stroke-width: 1.8; stroke-linecap: round; stroke-linejoin: round }
.ai-steps li b { font-weight: 900 }
.ai-steps li.done { color: #c9b8ff }
.ai-steps li.on { color: #fff; background: rgba(201, 184, 255, .24) }
/* 마무리 ① 네 칸이 함께 켜짐 + 빛이 왼쪽 → 오른쪽으로 한 번 훑음 */
.ai-steps.all li { color: #fff; background: rgba(201, 184, 255, .26); box-shadow: 0 0 24px -6px rgba(201, 184, 255, .8) }
.shine { position: absolute; top: -6px; bottom: -6px; left: -20%; width: 70px; pointer-events: none; opacity: 0; border-radius: 20px;
  background: linear-gradient(100deg, transparent, rgba(255, 255, 255, .55), transparent); filter: blur(2px) }
.ai-steps.all .shine { animation: shine 1.1s cubic-bezier(.45, 0, .55, 1) .25s both }
@keyframes shine { 0% { left: -20%; opacity: 0 } 15%, 85% { opacity: 1 } 100% { left: 105%; opacity: 0 } }
/* 마무리 ② 칸들은 사라지고, 같은 자리에 큰 PTSD 글자가 아래에서 차례로 떠오름 */
.ai-steps { transition: opacity .45s ease-in, transform .5s ease-in }
.ai-steps.gone { opacity: 0; transform: scale(.94) }
.ai-word { position: absolute; left: 0; right: 0; top: -12px; display: flex; justify-content: center; gap: 22px; pointer-events: none }
.ai-word span { font: 900 60px/1 Pretendard, sans-serif; color: #fff; opacity: 0; transform: translateY(18px) scale(.92); transition: opacity .55s ease-out, transform .7s cubic-bezier(.2, .7, .2, 1); will-change: transform, opacity }
.ai-word.on span { opacity: 1; transform: none }
.ai-sub { margin: 0; white-space: nowrap; font: 600 15px Pretendard, sans-serif; color: rgba(255, 255, 255, .72); opacity: 0; transform: translateY(-6px); transition: opacity .6s ease-out .75s, transform .6s ease-out .75s }
.ai-sub.on { opacity: 1; transform: translateY(-12px) } /* 큰 PTSD 글자 바로 아래에 붙게 (글자 상자 아래 여백만큼 올림) */
.ai-sub em { font-style: normal; font-weight: 900; color: #c9b8ff }
</style>
