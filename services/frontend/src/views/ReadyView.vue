<!-- 시작 준비: ① 모드(연습 · 실전) → ② 심사위원(분야 · 직책 · 우호도 · 얼굴, 더하기 · 빼기) → ③ 연습할 위원 고르기(연습만, 선택) → 장치 점검 → 질의응답
     처음 열면 지난번 구성(구성 기록 맨 위)을 얼굴까지 그대로 가져오고, 기록이 없으면 얼굴은 무작위입니다.
     실전은 RFP 평가 항목 배점 비율에 맞춰 출제합니다. -->
<template>
  <AppShell nav="대시보드" :active="p?.id" @add="openAdd()">
    <template v-if="p && tpl">
      <div class="mh"><div>
        <h1>{{ p.name }}<span v-if="p.date" class="bdg" :class="{ bad: dd.n <= 3 && dd.n >= 0 }">{{ dd.label }}</span></h1>
        <p v-if="p.date">발표 예정일 {{ fmtDate(p.date) }}</p>
      </div></div>

      <div class="rd">
        <div class="rd-main">
          <!-- ① 모드 -->
          <section class="rd-sec">
            <div class="rd-h"><span class="num">1</span><b>모드</b></div>
            <div class="rd-modes">
              <button v-for="m in modeCards" :key="m.key" class="rd-mode" :class="{ on: mode === m.key }" @click="mode = m.key">
                <span class="rd-mi"><Icon :n="m.icon" :s="20" /></span>
                <div><b>{{ MODES[m.key].long }}<em>{{ nextSeq(p, m.key) }}회차</em></b><p>{{ m.desc }}</p></div>
                <span class="rd-radio" />
              </button>
            </div>
          </section>

          <!-- ② 심사위원 -->
          <section class="rd-sec">
            <div class="rd-h"><span class="num">2</span><b>심사위원</b><em class="rd-cnt">{{ panel.length }}명</em>
              <div class="rd-hb">
                <button class="btn sm" :class="{ off: !p.panels.length }" :disabled="!p.panels.length" @click="hist = true"><Icon n="history" :s="14" />구성 기록<em v-if="p.panels.length" class="cntp">{{ p.panels.length }}</em></button>
                <button class="btn sm" @click="resetPanel">기본값</button>
              </div>
            </div>
            <div class="rd-js">
              <div v-for="j in panel" :key="j.id" class="rd-j">
                <div class="rd-fw">
                  <button class="rd-face" aria-label="얼굴 바꾸기" @click.stop="facePick = facePick === j.id ? null : j.id"><span v-html="faceSvg(j)" /><i><Icon n="edit" :s="10" /></i></button>
                  <div v-if="facePick === j.id" class="rd-fp" @click.stop>
                    <button v-for="f in FACE_IDS" :key="f" :class="{ on: j.face === f }" @click="j.face = f; facePick = null"><span v-html="FACE[f]" /></button>
                  </div>
                </div>
                <label class="rd-sel"><span>분야</span>
                  <select v-model="j.key"><option v-for="c in fieldOpts" :key="c.key" :value="c.key">{{ c.key }}</option></select></label>
                <label class="rd-sel"><span>직책</span>
                  <select v-model="j.rank"><option v-for="r in RANKS" :key="r">{{ r }}</option></select></label>
                <div class="rd-st" role="radiogroup" aria-label="우호도">
                  <button v-for="s in STANCES" :key="s.k" :class="[s.key, { on: j.stance === s.k }]" @click="j.stance = s.k">{{ s.k }}</button>
                </div>
                <button class="rd-x" aria-label="빼기" :disabled="panel.length <= 1" @click="removeSeat(j)"><Icon n="x" :s="15" /></button>
              </div>
            </div>
            <button class="rd-add" @click="addSeat"><Icon n="plus" :s="14" />심사위원 추가</button>
          </section>

          <!-- ③ 연습할 위원 (연습만) -->
          <section v-if="mode === 'practice'" class="rd-sec">
            <div class="rd-h"><span class="num">3</span><b>연습할 위원</b></div>
            <label class="rd-chk"><input v-model="catOn" type="checkbox" /><span class="box"><Icon n="check" :s="12" :w="3" /></span><b>일부 위원만 연습하기</b></label>
            <div v-if="catOn" class="rd-cats">
              <button v-for="j in panel" :key="j.id" class="rd-cat" :class="{ on: picked.includes(j.id) }" @click="toggleSeat(j.id)">
                <span class="rd-mf" v-html="faceSvg(j)" />
                <div><b>{{ seatName(panel, j) }}</b><small>{{ j.rank }} · {{ j.stance }} · 배점 {{ judgePoints(tpl, j.key) }}점</small></div>
                <Icon v-if="picked.includes(j.id)" n="ccheck" :s="18" />
              </button>
            </div>
            <p v-if="catOn && !picked.length" class="rd-warn"><Icon n="info" :s="14" />위원을 한 명 이상 골라 주세요.</p>
          </section>
        </div>

        <!-- 오른쪽 요약 -->
        <aside class="rd-side">
          <div class="rd-sum">
            <div class="rd-big">{{ MODES[mode].label }} {{ nextSeq(p, mode) }}회차</div>
            <dl>
              <div><dt>질문 분야</dt><dd>{{ catText }}</dd></div>
              <div><dt>심사위원</dt><dd>{{ shown.length }}명 · {{ panelText(shown) }}</dd></div>
              <div><dt>예상 질문</dt><dd>약 {{ expectQ }}개</dd></div>
            </dl>
            <button class="btn pri full lg" :class="{ off: !canStart }" :disabled="!canStart" @click="check = true">장치 점검 후 시작<Icon n="right" :s="16" /></button>
          </div>
        </aside>
      </div>
    </template>
    <template #overlay>
      <PanelHistory v-if="hist" :p="p" @close="hist = false" @load="load" />
      <MicCheckModal v-if="check" @close="check = false" @done="check = false; confirm = true" />
      <Confirm v-if="confirm" :title="`${MODES[mode].label} ${nextSeq(p, mode)}회차를 시작할까요?`" icon="mic" ok="시작" cancel="취소" @ok="go" @cancel="confirm = false">
        <p>시작하면 녹음이 켜집니다.</p>
      </Confirm>
    </template>
  </AppShell>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref, watchEffect } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { getProposal, dday, fmtDate, openAdd, nextSeq, setPending, toast } from '../lib/store'
import { TEMPLATES, judgePoints } from '../lib/templates'
import { MODES, RANKS, STANCES, FACE_IDS, defaultPanel, categories, panelText, faceSvg, randomFace, newSeat, newSeatId, seatName } from '../lib/panel'
import { FACE } from '../lib/faces'
import AppShell from '../components/AppShell.vue'
import MicCheckModal from '../components/MicCheckModal.vue'
import PanelHistory from '../components/PanelHistory.vue'
import Confirm from '../components/Confirm.vue'
import Icon from '../components/Icon.vue'

const route = useRoute()
const router = useRouter()
const p = computed(() => getProposal(route.params.id))
const tpl = computed(() => p.value?.template && TEMPLATES[p.value.template])
watchEffect(() => { if (!tpl.value) router.replace('/') })
const dd = computed(() => dday(p.value.date))
const check = ref(false)
const confirm = ref(false)
const hist = ref(false)
const facePick = ref(null)
const closePick = () => (facePick.value = null)
onMounted(() => document.addEventListener('click', closePick))
onBeforeUnmount(() => document.removeEventListener('click', closePick))

const modeCards = [
  { key: 'practice', icon: 'target', desc: '원하는 위원만 골라 연습' },
  { key: 'real', icon: 'flag', desc: 'RFP 평가 항목 배점에 맞춰 출제' },
]
const mode = ref(route.query.mode === 'real' ? 'real' : 'practice')
const cats = computed(() => categories(tpl.value))
const fieldOpts = cats
const catOn = ref(false)
const picked = ref([]) // 고른 자리 id
const toggleSeat = (id) => (picked.value = picked.value.includes(id) ? picked.value.filter((x) => x !== id) : [...picked.value, id])

// 처음엔 지난번 구성(얼굴 포함) 그대로, 기록이 없으면 기본 구성 + 무작위 얼굴
const copyPanel = (list) => {
  const used = []
  return list.map((j) => { const face = j.face || randomFace(used); used.push(face); return { ...j, id: newSeatId(), face } })
}
const panel = reactive(!tpl.value ? [] : p.value.panels[0] ? copyPanel(p.value.panels[0].panel) : defaultPanel(tpl.value))
const useCats = computed(() => mode.value === 'practice' && catOn.value && picked.value.length)
// 질의응답에 들어가는 자리 = 고른 위원(연습) 또는 전체
const shown = computed(() => (useCats.value ? panel.filter((j) => picked.value.includes(j.id)) : panel))
const pickedKeys = computed(() => [...new Set(shown.value.map((j) => j.key))])
const catText = computed(() => (useCats.value ? pickedKeys.value.join(' · ') : 'RFP 배점 기준'))
const expectQ = computed(() => (useCats.value ? tpl.value.questions.filter((q) => pickedKeys.value.includes(q.judge)).length : tpl.value.questions.length))
const canStart = computed(() => !(mode.value === 'practice' && catOn.value && !picked.value.length) && shown.value.length > 0)

function resetPanel() { panel.splice(0, panel.length, ...defaultPanel(tpl.value)); picked.value = [] }
function addSeat() { panel.push(newSeat(cats.value[0].key, panel.map((j) => j.face))) }
function removeSeat(j) { panel.splice(panel.indexOf(j), 1); picked.value = picked.value.filter((x) => x !== j.id) }
// 구성 기록 불러오기: 그 구성의 자리를 그대로 (얼굴 포함)
function load(k) {
  panel.splice(0, panel.length, ...copyPanel(k.panel))
  catOn.value = false; picked.value = []
  hist.value = false
  toast('심사위원 구성을 불러왔습니다.')
}
function go() {
  setPending(p.value.id, { mode: mode.value, cats: useCats.value ? pickedKeys.value : [], panel: shown.value })
  router.push(`/proposals/${p.value.id}/sim`)
}
</script>

<style scoped>
.rd { display: grid; grid-template-columns: minmax(0, 1fr) 300px; gap: 20px; align-items: start; max-width: 1280px }
.rd-main { background: var(--card); border: 1px solid var(--line); border-radius: 14px; box-shadow: var(--sh) }
.rd-sec { padding: 20px 24px 22px }
.rd-sec + .rd-sec { border-top: 1px solid var(--line) }
.rd-h { display: flex; align-items: center; gap: 8px; margin-bottom: 14px }
.rd-h b { font-size: 15px; font-weight: 700; color: var(--ink) }
.rd-cnt { font-style: normal; font-size: 12px; font-weight: 700; color: var(--ink3) }
.rd-hb { margin-left: auto; display: flex; gap: 6px }
.btn.sm { height: 32px; padding: 0 12px; font-size: 12px }
.cntp { font-style: normal; font-size: 11px; font-weight: 700; background: var(--chip); color: var(--chipT); border-radius: 10px; padding: 1px 7px }

.rd-modes { display: grid; grid-template-columns: 1fr 1fr; gap: 12px }
.rd-mode { position: relative; display: flex; align-items: center; gap: 14px; text-align: left; padding: 16px 18px; border: 1.5px solid var(--line2); border-radius: 12px; background: var(--card); color: var(--ink); font: inherit; cursor: pointer; transition: border-color .15s, background .15s }
.rd-mode:hover { border-color: var(--pri) }
.rd-mode.on { border-color: var(--pri); background: var(--chip) }
.rd-mi { width: 40px; height: 40px; border-radius: 10px; flex: none; display: flex; align-items: center; justify-content: center; background: var(--seg); color: var(--ink2) }
.rd-mode.on .rd-mi { background: var(--pri); color: #fff }
.rd-mode b { display: flex; align-items: center; gap: 8px; font-size: 15px }
.rd-mode b em { font-style: normal; font-size: 11px; font-weight: 700; color: var(--ink3); background: var(--seg); border-radius: 6px; padding: 2px 7px }
.rd-mode.on b em { background: var(--card); color: var(--chipT) }
.rd-mode p { margin-top: 3px; font-size: 13px; color: var(--ink2) }
.rd-radio { position: absolute; top: 50%; right: 16px; margin-top: -9px; width: 18px; height: 18px; border-radius: 50%; border: 2px solid var(--line2) }
.rd-mode.on .rd-radio { border: 5px solid var(--pri); background: #fff }

.rd-chk { display: inline-flex; align-items: center; gap: 10px; cursor: pointer }
.rd-chk input { position: absolute; opacity: 0; pointer-events: none }
.rd-chk .box { width: 20px; height: 20px; border-radius: 6px; border: 2px solid var(--line2); flex: none; display: flex; align-items: center; justify-content: center; color: transparent }
.rd-chk input:checked + .box { background: var(--pri); border-color: var(--pri); color: #fff }
.rd-chk input:focus-visible + .box { box-shadow: 0 0 0 3px var(--chip) }
.rd-chk b { font-size: 14px; color: var(--ink) }
.rd-cats { display: grid; grid-template-columns: repeat(auto-fill, minmax(200px, 1fr)); gap: 8px; margin-top: 14px; padding-left: 30px }
.rd-cat { display: flex; align-items: center; gap: 10px; padding: 10px 12px; border: 1px solid var(--line2); border-radius: 10px; background: var(--card); color: var(--ink); font: inherit; text-align: left; cursor: pointer }
.rd-cat:hover { border-color: var(--pri) }
.rd-cat.on { border-color: var(--pri); background: var(--chip) }
.rd-cat > div { flex: 1; min-width: 0 }
.rd-cat b { display: block; font-size: 13px }
.rd-cat small { display: block; font-size: 11px; color: var(--ink3); white-space: nowrap; overflow: hidden; text-overflow: ellipsis }
.rd-cat svg { color: var(--pri); flex: none }
.rd-mf { width: 32px; height: 32px; border-radius: 50%; overflow: hidden; flex: none; background: var(--seg) }
.rd-mf :deep(svg) { width: 100%; height: 100%; color: inherit }
.rd-warn { display: flex; align-items: center; gap: 6px; margin: 10px 0 0 30px; font-size: 12px; font-weight: 600; color: var(--bad) }

.rd-js { display: flex; flex-direction: column }
.rd-j { display: grid; grid-template-columns: 48px 150px 190px minmax(180px, 1fr) 30px; align-items: center; gap: 12px; padding: 10px 0; border-top: 1px solid var(--line) }
.rd-j:first-child { border-top: 0; padding-top: 0 }
.rd-fw { position: relative }
.rd-face { position: relative; width: 44px; height: 44px; padding: 0; border: 2px solid transparent; border-radius: 50%; background: var(--seg); cursor: pointer; display: block }
.rd-face > span { display: block; width: 100%; height: 100%; border-radius: 50%; overflow: hidden }
.rd-face > span :deep(svg) { width: 100%; height: 100% }
.rd-face:hover { border-color: var(--pri) }
.rd-face i { position: absolute; right: -3px; bottom: -3px; width: 18px; height: 18px; border-radius: 50%; background: var(--card); border: 1px solid var(--line2); color: var(--ink2); display: flex; align-items: center; justify-content: center }
.rd-fp { position: absolute; z-index: 10; top: 52px; left: 0; display: grid; grid-template-columns: repeat(4, 44px); gap: 6px; padding: 10px; background: var(--card); border: 1px solid var(--line2); border-radius: 12px; box-shadow: 0 16px 40px -16px rgba(20, 10, 60, .4) }
.rd-fp button { width: 44px; height: 44px; padding: 0; border: 2px solid transparent; border-radius: 50%; overflow: hidden; background: var(--seg); cursor: pointer }
.rd-fp button span { display: block; width: 100%; height: 100% }
.rd-fp button span :deep(svg) { width: 100%; height: 100% }
.rd-fp button.on, .rd-fp button:hover { border-color: var(--pri) }
.rd-sel { display: flex; align-items: center; gap: 8px; height: 34px; padding: 0 10px; border: 1px solid var(--line2); border-radius: 8px; background: var(--field) }
.rd-sel span { font-size: 11px; font-weight: 700; color: var(--ink3); flex: none }
.rd-sel select { flex: 1; min-width: 0; border: 0; outline: 0; background: transparent; font: inherit; font-size: 13px; color: var(--ink); cursor: pointer }
.rd-st { display: grid; grid-template-columns: repeat(3, 1fr); background: var(--seg); border-radius: 8px; padding: 3px; gap: 2px }
.rd-st button { height: 28px; border: 0; border-radius: 6px; background: transparent; font: inherit; font-size: 12px; font-weight: 600; color: var(--ink3); cursor: pointer }
.rd-st button:hover { color: var(--ink) }
.rd-st button.on { color: #fff }
.rd-st button.friendly.on { background: #16924f }
.rd-st button.neutral.on { background: #6b6a85 }
.rd-st button.hostile.on { background: #d92d4b }
.rd-x { width: 30px; height: 30px; border: 0; border-radius: 8px; background: none; color: var(--ink3); cursor: pointer; display: flex; align-items: center; justify-content: center }
.rd-x:hover:not(:disabled) { background: var(--badBg); color: var(--bad) }
.rd-x:disabled { opacity: .3; cursor: default }
.rd-add { margin-top: 12px; width: 100%; height: 40px; border: 1.5px dashed var(--line2); border-radius: 10px; background: none; font: inherit; font-size: 13px; font-weight: 600; color: var(--ink2); cursor: pointer; display: flex; align-items: center; justify-content: center; gap: 6px }
.rd-add:hover { border-color: var(--pri); color: var(--pri) }

.rd-side { position: sticky; top: 0 }
.rd-sum { background: var(--card); border: 1px solid var(--line); border-radius: 14px; box-shadow: var(--sh); padding: 20px }
.rd-big { font-size: 22px; font-weight: 800; letter-spacing: -.02em; color: var(--ink); margin-bottom: 14px }
.rd-sum dl { display: flex; flex-direction: column; border-top: 1px solid var(--line); margin-bottom: 16px }
.rd-sum dl > div { display: flex; justify-content: space-between; gap: 12px; padding: 10px 0; border-bottom: 1px solid var(--line); font-size: 13px }
.rd-sum dt { color: var(--ink3); flex: none }
.rd-sum dd { color: var(--ink); font-weight: 600; text-align: right }
</style>
