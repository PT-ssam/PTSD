<!-- 녹음 재생: 재생 아이콘 + 길이(예: 0:24)만. LIVE 모드에서는 서버 WAV 녹음 파일을 미리 받아 길이를 보여 주고 재생합니다.
     한 번 재생하면 가는 막대가 나와서, 끌거나 눌러 원하는 곳으로 옮겨 다시 들을 수 있음(멈춘 상태에서도) -->
<template>
  <span class="play" :class="{ playing: on, disabled: missing, seek: canSeek }" :title="missing ? '녹음 없음' : '녹음 듣기'" @click.stop>
    <button type="button" class="pc-b" :aria-label="missing ? '녹음 없음' : on ? '일시 정지' : '재생'" :disabled="missing" @click="toggle"><Icon :n="on ? 'pause' : 'play'" :s="11" /></button>
    <input v-if="canSeek" class="pc-r" type="range" min="0" :max="dur" step="1" :value="t" aria-label="재생 위치" :style="{ '--p': (t / dur) * 100 + '%' }" @input="seek($event.target.value)" />
    <span class="pc-t">{{ label }}</span>
  </span>
</template>
<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { sessions } from '../lib/api'
import { getCachedTurnAudio, setCachedTurnAudio } from '../lib/dashboardData'
import Icon from './Icon.vue'

const props = defineProps({
  sec: { type: Number, default: 0 },
  text: { type: String, default: '' },
  sessionId: { type: [String, Number], default: '' },
  turnId: { type: String, default: '' },
})

const isLiveAudio = computed(() => Boolean(props.sessionId && props.turnId))
const on = ref(false)
const loading = ref(false)
const missing = ref(false)
const t = ref(0)
const dur = ref(0)
let iv = 0
let audio = null
let objectUrl = null

const fmt = (s) => `${Math.floor(s / 60)}:${String(Math.floor(s) % 60).padStart(2, '0')}`
const label = computed(() => {
  if (props.text) return props.text
  if (missing.value) return '-'
  const total = dur.value || props.sec
  if (total) return on.value || canSeek.value ? `${fmt(t.value)} / ${fmt(total)}` : fmt(total)
  return on.value ? fmt(t.value) : ''
})

// 막대: 실제 녹음(길이를 아는 것)을 한 번 재생했거나 위치를 옮긴 뒤부터
const started = ref(false)
const canSeek = computed(() => isLiveAudio.value && dur.value > 0 && started.value)
function seek(v) {
  if (!audio) return
  audio.currentTime = Number(v)
  t.value = Math.floor(audio.currentTime || 0)
}
let wantPlay = false
async function toggle() {
  if (missing.value) return
  if (loading.value) { wantPlay = true; return } // 길이를 받는 중에 누르면 받은 뒤 바로 재생
  if (!isLiveAudio.value) {
    on.value = !on.value
    clearInterval(iv)
    if (on.value) iv = setInterval(() => { if (++t.value >= (props.sec || 30)) { on.value = false; t.value = 0; clearInterval(iv) } }, 1000)
    return
  }
  if (!audio) await prepare()
  if (!audio) return
  if (on.value) { audio.pause(); on.value = false }
  else { await audio.play().catch(() => {}); on.value = !audio.paused; started.value = true }
}

// 녹음 파일을 받아 길이만 먼저 읽음(재생은 누를 때)
async function prepare() {
  if (audio || loading.value || missing.value) return
  loading.value = true
  try {
    let blob = getCachedTurnAudio(props.sessionId, props.turnId)
    if (blob === undefined) {
      blob = await sessions.turnAudio(props.sessionId, props.turnId)
      setCachedTurnAudio(props.sessionId, props.turnId, blob)
    }
    if (!alive) return
    if (!blob) { missing.value = true; return }
    objectUrl = URL.createObjectURL(blob)
    audio = new Audio(objectUrl)
    audio.addEventListener('loadedmetadata', () => { if (Number.isFinite(audio.duration)) dur.value = Math.round(audio.duration) })
    audio.addEventListener('timeupdate', () => { t.value = Math.floor(audio.currentTime || 0) })
    audio.addEventListener('ended', () => { on.value = false; t.value = 0; audio.currentTime = 0 })
    if (wantPlay) { wantPlay = false; await audio.play().catch(() => {}); on.value = !audio.paused; started.value = true }
  } catch {
    missing.value = true
  } finally {
    loading.value = false
  }
}

let alive = true
onMounted(() => { if (isLiveAudio.value) prepare() })
onBeforeUnmount(() => {
  alive = false
  clearInterval(iv)
  if (audio) { audio.pause(); audio = null }
  if (objectUrl) { URL.revokeObjectURL(objectUrl); objectUrl = null }
})
</script>
<style scoped>
.play { gap: 6px; padding: 2px 10px 2px 4px }
.pc-b { display: inline-flex; align-items: center; justify-content: center; width: 20px; height: 20px; padding: 0; border: 0; border-radius: 50%; background: none; color: inherit; cursor: pointer }
.pc-b:disabled { cursor: default }
.pc-t { font-variant-numeric: tabular-nums; white-space: nowrap }
.pc-r { width: 110px; height: 4px; margin: 0; appearance: none; -webkit-appearance: none; border-radius: 2px; cursor: pointer;
  background: linear-gradient(to right, var(--pri) var(--p), color-mix(in srgb, var(--pri) 22%, transparent) var(--p)) }
.pc-r::-webkit-slider-thumb { -webkit-appearance: none; width: 11px; height: 11px; border-radius: 50%; background: var(--pri); border: 2px solid #fff; box-shadow: 0 0 0 1px var(--pri) }
.pc-r::-moz-range-thumb { width: 11px; height: 11px; border-radius: 50%; background: var(--pri); border: 2px solid #fff }
</style>
