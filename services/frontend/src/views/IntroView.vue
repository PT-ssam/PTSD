<!-- 서비스 소개 (시안): 로그인 전에 보는 한 장짜리 소개 화면.
     큰 제목 → 흘러가는 키워드 → 사용 순서 5단계(작은 화면 미리보기가 넘어감) → 기능 → 원칙 → 시작하기.
     화면 미리보기는 실제 화면을 줄여 그린 그림(목업 데이터) -->
<template>
  <div class="it">
    <header class="it-top">
      <div class="it-logo"><MascotMark :size="30" /><b>PTSD</b></div>
      <nav><a href="#steps">사용 순서</a><a href="#features">기능</a><a href="#rules">원칙</a></nav>
      <button class="it-login" type="button" @click="router.push('/login')">로그인</button>
    </header>

    <!-- 큰 제목: 글자가 한 자씩 써지고 끝에 커서 -->
    <section class="it-hero">
      <h1>{{ typed }}<i class="cur" /></h1>
      <p>RFP와 제안서를 올리면 AI 심사위원이 질문하고, 평가표대로 채점합니다.</p>
    </section>

    <!-- 흘러가는 키워드 -->
    <div class="it-mq" aria-hidden="true"><div class="track"><span v-for="(k, i) in [...CHIPS, ...CHIPS]" :key="i"><i />{{ k }}</span></div></div>

    <!-- 사용 순서: 미리보기 카드 + 아래 단계 동그라미 -->
    <section id="steps" class="it-steps">
      <button class="nav l" type="button" aria-label="이전 단계" @click="go(step - 1)"><Icon n="right" :s="16" /></button>
      <div class="stage">
        <Transition name="sl" mode="out-in">
          <div :key="step" class="slide">
            <small>{{ STEPS[step].tag }}</small>
            <h2>{{ STEPS[step].title }}</h2>
            <!-- 1. 자료 올리기 -->
            <div v-if="step === 0" class="mk files">
              <div v-for="f in FILES" :key="f.n" class="fr"><span class="ft" :class="f.t">{{ f.t.toUpperCase() }}</span><div><b>{{ f.n }}</b><small>{{ f.m }}</small></div><span class="ok"><Icon n="check" :s="13" :w="3" /></span></div>
              <p class="note">자료 세 개를 확인했습니다. 분석을 시작할까요?</p>
            </div>
            <!-- 2. 심사위원 구성 -->
            <div v-else-if="step === 1" class="mk judges">
              <div v-for="j in JUDGES" :key="j.k" class="jc"><span class="face" v-html="faceSvg({ avatarId: j.a, affinityCode: j.c })" /><b>{{ j.k }} 위원</b><small>{{ j.r }}</small><em :class="j.s">{{ j.sl }}</em></div>
            </div>
            <!-- 3. 질의응답 -->
            <div v-else-if="step === 2" class="mk qa">
              <div class="qb"><span class="face" v-html="faceSvg({ avatarId: 'f1', affinityCode: 'CHALLENGING' })" /><p><b>수행 위원</b>망분리 환경에서 클라우드 LLM을 어떤 경로로 호출합니까?</p></div>
              <div class="ab"><p>전용 회선과 API 게이트웨이를 거쳐 호출하며, 개인정보는 비식별 처리 후 전송합니다.</p></div>
              <div class="qb tail"><span class="face" v-html="faceSvg({ avatarId: 'f1', affinityCode: 'CHALLENGING' })" /><p><b>꼬리질문</b>비식별 처리는 어느 단계에서 검증합니까?</p></div>
              <div class="rec"><i />녹음 중 · 12:40</div>
            </div>
            <!-- 4. 채점 · 보고서 -->
            <div v-else-if="step === 3" class="mk rep">
              <div class="mt"><div v-for="(m, i) in METRIC_DEMO" :key="m.k" :class="{ lo: i === 0 }"><span>{{ m.k }}</span><b>{{ m.v }}</b></div></div>
              <div class="pts"><div v-for="it in ITEMS_DEMO" :key="it.n" class="pr"><b>{{ it.n }}</b><div class="sq" :style="{ '--cols': 30 }"><i v-for="k in it.p" :key="k" :class="k <= it.g ? 'g' : 'l'" /></div></div></div>
            </div>
            <!-- 5. 대시보드 -->
            <div v-else class="mk dash">
              <RadarChart :axes="['사업', '기술', '수행', '재무', '운영']" :series="RADAR_DEMO" draw-key="intro" :selected="2" />
              <div class="dside"><b>수행 <em>4.0</em></b><small>반복해서 낮은 주제 3개</small><span class="chip">클라우드 LLM 호출 경로</span><span class="chip">반출 데이터 검증 절차</span></div>
            </div>
          </div>
        </Transition>
      </div>
      <button class="nav r" type="button" aria-label="다음 단계" @click="go(step + 1)"><Icon n="right" :s="16" /></button>
      <ol class="dots">
        <li v-for="(s, i) in STEPS" :key="s.title" :class="{ on: i === step, done: i < step }" @click="go(i)"><span>{{ String(i + 1).padStart(2, '0') }}</span><b>{{ s.short }}</b></li>
      </ol>
    </section>

    <!-- 기능 -->
    <section id="features" class="it-sec">
      <h2>심사장에서 받을 질문을, 미리</h2>
      <div class="feat">
        <div v-for="f in FEATURES" :key="f.t" class="feat-c"><span class="feat-i"><Icon :n="f.i" :s="18" /></span><b>{{ f.t }}</b><p>{{ f.d }}</p></div>
      </div>
    </section>

    <!-- 원칙 -->
    <section id="rules" class="it-sec">
      <h2>AI는 돕고, 판단은 근거와 사람이</h2>
      <div class="rules">
        <div v-for="(r, i) in RULES" :key="r.t" class="rc"><em>{{ String(i + 1).padStart(2, '0') }}</em><small>{{ r.e }}</small><b>{{ r.t }}</b><p>{{ r.d }}</p></div>
      </div>
    </section>

    <section class="it-cta">
      <h2>다음 발표, 오늘 한 번 미리 서 보세요.</h2>
      <button class="btn pri lg" type="button" @click="router.push('/login')">시작하기<Icon n="right" :s="15" /></button>
    </section>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { faceSvg } from '../lib/panel'
import MascotMark from '../components/MascotMark.vue'
import RadarChart from '../components/RadarChart.vue'
import Icon from '../components/Icon.vue'

const router = useRouter()
const route = useRoute()
const TITLE = '제안 발표 질의응답, 심사장처럼 미리'
const CHIPS = ['RFP 평가 항목', '사업 위원', '기술 위원', '수행 위원', '재무 위원', '운영 위원', '꼬리질문', '끼어들기', '모범 답안', '판단 근거', '배점 환산', '반복 약점', '실전 모드', '연습 모드']
const STEPS = [
  { short: '자료 올리기', tag: '자료 올리기', title: 'RFP와 제안서를 올려 주세요.' },
  { short: '위원 구성', tag: '심사위원 구성', title: 'RFP 평가 항목에 맞춰 위원을 꾸립니다.' },
  { short: '질의응답', tag: '질의응답', title: '실제 심사처럼 묻고, 꼬리질문까지' },
  { short: '채점', tag: '채점 · 보고서', title: '평가표 기준으로 지표별 점수를 매깁니다.' },
  { short: '대시보드', tag: '대시보드', title: '약한 분야와 반복되는 약점을 모아 봅니다.' },
]
const FILES = [
  { t: 'pdf', n: '데이터플랫폼_제안요청서.pdf', m: 'RFP · 평가 항목 5개' },
  { t: 'pdf', n: '기술제안서_v5.pdf', m: '제안서 · 188쪽' },
  { t: 'ppt', n: '발표자료_최종.pptx', m: '발표 자료 · 22장' },
]
const JUDGES = [
  { k: '재무', r: '사업비 산정 · 임원', a: 'm2', c: 'NEUTRAL', s: 'neutral', sl: '중립' },
  { k: '기술', r: '아키텍처 · 실무진', a: 'm3', c: 'FRIENDLY', s: 'friendly', sl: '우호' },
  { k: '수행', r: '정보보호 · 팀장', a: 'f1', c: 'CHALLENGING', s: 'hostile', sl: '공격' },
  { k: '사업', r: '정책 · 대학교수', a: 'f2', c: 'NEUTRAL', s: 'neutral', sl: '중립' },
  { k: '운영', r: '유지보수 · 실무진', a: 'm4', c: 'NEUTRAL', s: 'neutral', sl: '중립' },
]
const METRIC_DEMO = [{ k: '정확성', v: '5.8' }, { k: '논리성', v: '7.4' }, { k: '설득력', v: '6.9' }, { k: '대응태도', v: '8.1' }]
const ITEMS_DEMO = [{ n: '데이터 아키텍처', p: 30, g: 25 }, { n: '정보보호·망분리', p: 20, g: 12 }, { n: '사업 관리·예산', p: 15, g: 11 }]
const RADAR_DEMO = [
  { label: '처음 회차', color: '#9b94b8', dashed: true, values: [4.2, 4.8, 2.8, 4.1, 5.0] },
  { label: '누적 평균', color: '#5b2ee6', fill: true, values: [6.5, 7.1, 4.0, 5.3, 7.3] },
]
const FEATURES = [
  { i: 'file', t: 'RFP 평가표 기준 채점', d: '정확성 · 논리성 · 설득력 · 대응태도를 평가 항목별 배점으로 환산합니다.' },
  { i: 'eye', t: '판단 근거와 모범 답안', d: '점수마다 제안서 원문 위치와 더 나은 답변 예시를 함께 보여 줍니다.' },
  { i: 'flag', t: '실전과 같은 조건', d: '실전 모드는 늘 같은 위원 구성이라 회차끼리 공정하게 비교할 수 있습니다.' },
  { i: 'target', t: '반복 약점 추적', d: '여러 번 낮게 나온 질문을 모아 다음 연습에서 바로 고를 수 있습니다.' },
]
const RULES = [
  { e: 'AI QUESTION', t: '질문은 AI가', d: 'RFP와 제안서를 읽고 위원별 예상 질문을 만듭니다.' },
  { e: 'RUBRIC', t: '채점은 평가표대로', d: '지표마다 1~10점 기준표에 맞춰 점수를 매깁니다.' },
  { e: 'SOURCE', t: '근거는 원문 그대로', d: '판단에 쓴 제안서 쪽수와 문장을 그대로 보여 줍니다.' },
  { e: 'PRESENTER', t: '정리는 발표자가', d: '질문 평가와 북마크로 다음 연습을 직접 고릅니다.' },
]

// 제목 타이핑
const n = ref(0)
const typed = computed(() => TITLE.slice(0, n.value))
// 단계 자동 넘김 (6초). 직접 누르면 그 단계부터 다시
const step = ref(0)
let tType = 0, tStep = 0
const go = (i) => { step.value = (i + STEPS.length) % STEPS.length; clearInterval(tStep); tStep = setInterval(() => go(step.value + 1), 6000) }
onMounted(() => {
  tType = setInterval(() => { if (n.value < TITLE.length) n.value++; else clearInterval(tType) }, 70)
  go(Math.max(0, Math.min(STEPS.length - 1, (Number(route.query.step) || 1) - 1)))
  if (route.query.step) document.querySelector('#steps')?.scrollIntoView()
})
onBeforeUnmount(() => { clearInterval(tType); clearInterval(tStep) })
</script>

<style scoped>
.it { min-height: 100vh; overflow-y: auto; height: 100vh; color: var(--ink);
  background: radial-gradient(900px 520px at 85% -10%, color-mix(in srgb, var(--pri) 16%, transparent), transparent 70%),
    radial-gradient(800px 600px at -10% 40%, color-mix(in srgb, var(--pri) 10%, transparent), transparent 70%), var(--app) }
.it-top { position: sticky; top: 0; z-index: 5; display: flex; align-items: center; gap: 24px; padding: 16px clamp(20px, 5vw, 80px); backdrop-filter: blur(10px); background: color-mix(in srgb, var(--app) 70%, transparent) }
.it-logo { display: flex; align-items: center; gap: 8px } .it-logo b { font-size: 20px; font-weight: 900; letter-spacing: -.02em }
.it-top nav { margin: 0 auto; display: flex; gap: 28px } .it-top nav a { font-size: 14px; font-weight: 600; color: var(--ink2); text-decoration: none } .it-top nav a:hover { color: var(--pri) }
.it-login { height: 38px; padding: 0 20px; border-radius: 19px; border: 1px solid var(--line2); background: var(--card); font: inherit; font-size: 14px; font-weight: 700; color: var(--ink); cursor: pointer }
.it-login:hover { border-color: var(--pri); color: var(--pri) }

.it-hero { max-width: 1100px; margin: 70px auto 0; padding: 0 24px }
.it-hero h1 { font-size: clamp(32px, 4.4vw, 54px); font-weight: 900; letter-spacing: -.03em; min-height: 1.3em }
.it-hero .cur { display: inline-block; width: 22px; height: 4px; margin-left: 8px; background: var(--pri); vertical-align: middle; animation: blink 1s steps(1) infinite }
@keyframes blink { 50% { opacity: 0 } }
.it-hero p { margin-top: 14px; font-size: 17px; color: var(--ink2) }

.it-mq { margin: 44px 0 36px; overflow: hidden; mask-image: linear-gradient(90deg, transparent, #000 10%, #000 90%, transparent) }
.it-mq .track { display: flex; gap: 12px; width: max-content; animation: mq 40s linear infinite }
.it-mq span { display: inline-flex; align-items: center; gap: 8px; height: 38px; padding: 0 18px; border-radius: 19px; background: color-mix(in srgb, var(--card) 80%, transparent); border: 1px solid var(--line); font-size: 13.5px; font-weight: 700; color: var(--ink2); white-space: nowrap }
.it-mq span i { width: 6px; height: 6px; border-radius: 50%; background: var(--pri) }
@keyframes mq { to { transform: translateX(-50%) } }

.it-steps { position: relative; max-width: 1000px; margin: 0 auto; padding: 0 64px }
.stage { min-height: 420px; padding: 40px 56px; border-radius: 28px; background: color-mix(in srgb, var(--card) 70%, transparent); border: 1px solid var(--line); box-shadow: var(--sh); display: flex; align-items: center; justify-content: center }
.slide { width: 100%; max-width: 620px }
.slide > small { font-size: 12.5px; font-weight: 700; color: var(--pri) }
.slide > h2 { margin: 4px 0 18px; font-size: 22px; font-weight: 800; letter-spacing: -.02em }
.sl-enter-active, .sl-leave-active { transition: opacity .3s, transform .3s cubic-bezier(.2, .7, .2, 1) }
.sl-enter-from { opacity: 0; transform: translateX(24px) } .sl-leave-to { opacity: 0; transform: translateX(-16px) }
.nav { position: absolute; top: 210px; width: 40px; height: 40px; border-radius: 50%; border: 1px solid var(--line); background: var(--card); color: var(--ink2); display: flex; align-items: center; justify-content: center; cursor: pointer; box-shadow: var(--sh) }
.nav.l { left: 4px } .nav.l :deep(svg) { transform: rotate(180deg) } .nav.r { right: 4px }
.nav:hover { color: var(--pri); border-color: var(--pri) }
.mk { border-radius: 18px; background: var(--card); border: 1px solid var(--line); padding: 18px 20px; box-shadow: 0 10px 30px -18px rgba(40, 25, 120, .35) }
.face { display: block; width: 40px; height: 40px; border-radius: 50%; overflow: hidden; flex: none } .face :deep(svg) { width: 100%; height: 100% }

.files .fr { display: flex; align-items: center; gap: 14px; padding: 12px 0; border-top: 1px solid var(--line) } .files .fr:first-child { border-top: 0 }
.ft { width: 46px; height: 46px; border-radius: 12px; color: #fff; font-size: 12px; font-weight: 800; display: flex; align-items: center; justify-content: center }
.ft.pdf { background: #d9473f } .ft.ppt { background: #e07b2a }
.files .fr > div { flex: 1; min-width: 0 } .files b { display: block; font-size: 14px } .files small { font-size: 12.5px; color: var(--ink3) }
.ok { width: 26px; height: 26px; border-radius: 50%; background: var(--okBg); color: var(--ok); display: flex; align-items: center; justify-content: center }
.note { margin: 10px 0 0; padding: 10px 14px; border-radius: 10px; background: var(--chip); color: var(--chipT); font-size: 13px; font-weight: 600 }

.judges { display: grid; grid-template-columns: repeat(5, 1fr); gap: 10px }
.jc { display: flex; flex-direction: column; align-items: center; gap: 4px; padding: 14px 6px; border-radius: 14px; background: var(--soft); text-align: center }
.jc .face { width: 52px; height: 52px } .jc b { font-size: 13px } .jc small { font-size: 11px; color: var(--ink3) }
.jc em { font-style: normal; margin-top: 4px; font-size: 11px; font-weight: 700; padding: 2px 8px; border-radius: 6px }
.jc em.friendly { background: var(--okBg); color: var(--ok) } .jc em.neutral { background: var(--seg); color: var(--ink2) } .jc em.hostile { background: var(--badBg); color: var(--bad) }

.qa { display: flex; flex-direction: column; gap: 10px }
.qb { display: flex; gap: 10px; align-items: flex-start } .qb p, .ab p { margin: 0; padding: 10px 14px; border-radius: 14px; font-size: 13.5px; line-height: 1.55 }
.qb p { background: var(--soft); border-top-left-radius: 4px } .qb p b { display: block; font-size: 12px; color: var(--pri) }
.qb.tail p b { color: var(--bad) }
.ab { display: flex; justify-content: flex-end } .ab p { max-width: 78%; background: var(--pri); color: #fff; border-top-right-radius: 4px }
.rec { align-self: flex-start; display: inline-flex; align-items: center; gap: 6px; font-size: 12px; font-weight: 700; color: var(--bad) } .rec i { width: 8px; height: 8px; border-radius: 50%; background: var(--bad); animation: blink 1.2s steps(1) infinite }

.rep .mt { display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px }
.rep .mt div { padding: 10px 12px; border-radius: 10px; background: var(--soft) } .rep .mt span { display: block; font-size: 12px; color: var(--ink3) } .rep .mt b { font-size: 22px; font-weight: 800 }
.rep .mt div.lo { background: var(--badBg) } .rep .mt div.lo span, .rep .mt div.lo b { color: var(--bad) }
.rep .pts { margin-top: 14px; display: flex; flex-direction: column; gap: 10px }
.pr { display: grid; grid-template-columns: 120px minmax(0, 1fr); align-items: center; gap: 12px } .pr b { font-size: 12.5px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis }
.sq { display: grid; grid-template-columns: repeat(var(--cols), 1fr); gap: 3px } .sq i { aspect-ratio: 1; border-radius: 3px }
.sq i.g { background: var(--pri) } .sq i.l { box-shadow: inset 0 0 0 1.5px color-mix(in srgb, var(--bad) 60%, transparent) }

.dash { display: grid; grid-template-columns: 240px minmax(0, 1fr); gap: 20px; align-items: center; --rd-max: 240px }
.dside { display: flex; flex-direction: column; gap: 8px; align-items: flex-start } .dside b { font-size: 18px } .dside b em { font-style: normal; color: var(--bad) }
.dside small { font-size: 12.5px; color: var(--ink3) } .chip { font-size: 12px }

.dots { list-style: none; margin: 34px 0 0; padding: 0; display: flex; justify-content: center; gap: 28px }
.dots li { display: flex; flex-direction: column; align-items: center; gap: 10px; cursor: pointer }
.dots li span { width: 64px; height: 64px; border-radius: 50%; display: flex; align-items: center; justify-content: center; font-size: 18px; font-weight: 800; color: var(--ink3); background: var(--card); border: 1px solid var(--line); transition: all .3s }
.dots li b { font-size: 13px; font-weight: 600; color: var(--ink3) }
.dots li.done span { color: var(--pri); border-color: color-mix(in srgb, var(--pri) 40%, transparent) }
.dots li.on span { color: #fff; background: var(--pri); border-color: var(--pri); box-shadow: 0 0 0 6px color-mix(in srgb, var(--pri) 15%, transparent) }
.dots li.on b { color: var(--ink) }

.it-sec { max-width: 1100px; margin: 110px auto 0; padding: 0 24px }
.it-sec > h2 { font-size: 30px; font-weight: 900; letter-spacing: -.03em; margin-bottom: 26px }
.feat { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 16px }
.feat-c { padding: 22px; border-radius: 20px; background: var(--card); border: 1px solid var(--line); box-shadow: var(--sh) }
.feat-i { width: 40px; height: 40px; border-radius: 12px; background: var(--chip); color: var(--chipT); display: flex; align-items: center; justify-content: center; margin-bottom: 14px }
.feat-c b { display: block; font-size: 16px; font-weight: 800 } .feat-c p { margin: 8px 0 0; font-size: 13.5px; line-height: 1.6; color: var(--ink2) }
.rules { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 16px }
.rc { padding: 22px; border-radius: 20px; background: color-mix(in srgb, var(--card) 60%, transparent); border: 1px solid var(--line) }
.rc em { font-style: normal; font-size: 28px; font-weight: 900; color: var(--pri) } .rc small { display: block; margin-top: 4px; font-size: 11px; font-weight: 800; letter-spacing: .08em; color: var(--ink3) }
.rc b { display: block; margin-top: 12px; font-size: 16px; font-weight: 800 } .rc p { margin: 6px 0 0; font-size: 13.5px; line-height: 1.6; color: var(--ink2) }
.it-cta { margin: 110px auto 0; padding: 0 24px 100px; text-align: center } .it-cta h2 { font-size: 28px; font-weight: 900; letter-spacing: -.03em; margin-bottom: 20px }
.it-cta .btn { display: inline-flex; gap: 6px; padding: 0 28px }
@media (max-width: 900px) { .feat, .rules { grid-template-columns: 1fr 1fr } .it-top nav { display: none } .judges { grid-template-columns: repeat(3, 1fr) } .dash { grid-template-columns: 1fr } .it-steps { padding: 0 16px } .nav { display: none } .stage { padding: 28px 20px } .dots { gap: 12px } .dots li span { width: 48px; height: 48px; font-size: 15px } }
@media (prefers-reduced-motion: reduce) { .it-mq .track { animation: none } }
</style>
