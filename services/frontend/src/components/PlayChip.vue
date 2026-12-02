<!-- 녹음 재생: 재생 아이콘 + 길이(예: 0:24). LIVE 모드에서는 서버 WAV 녹음 파일을 재생합니다. -->
<template>
  <span class="play" :class="{ playing: on, disabled: missing }" @click.stop="toggle"><Icon :n="on ? 'pause' : 'play'" :s="11" />{{ label }}</span>
</template>
<script setup>
import { computed, onBeforeUnmount, ref } from 'vue'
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
  if (missing.value) return '녹음 없음'
  if (loading.value) return '불러오는 중'
  const total = dur.value || props.sec
  if (total) return on.value ? `${fmt(t.value)} / ${fmt(total)}` : fmt(total)
  return isLiveAudio.value ? (on.value ? `${fmt(t.value)}` : '음성 듣기') : ''
})

async function toggle() {
  if (missing.value || loading.value) return
  if (!isLiveAudio.value) {
    on.value = !on.value
    clearInterval(iv)
    if (on.value) iv = setInterval(() => { if (++t.value >= (props.sec || 30)) { on.value = false; t.value = 0; clearInterval(iv) } }, 1000)
    return
  }
  if (audio) {
    if (on.value) { audio.pause(); on.value = false }
    else { await audio.play().catch(() => {}); on.value = !audio.paused }
    return
  }
  loading.value = true
  try {
    let blob = getCachedTurnAudio(props.sessionId, props.turnId)
    if (blob === undefined) {
      blob = await sessions.turnAudio(props.sessionId, props.turnId)
      setCachedTurnAudio(props.sessionId, props.turnId, blob)
    }
    if (!blob) { missing.value = true; return }
    objectUrl = URL.createObjectURL(blob)
    audio = new Audio(objectUrl)
    audio.addEventListener('loadedmetadata', () => { if (Number.isFinite(audio.duration)) dur.value = Math.round(audio.duration) })
    audio.addEventListener('timeupdate', () => { t.value = Math.floor(audio.currentTime || 0) })
    audio.addEventListener('ended', () => { on.value = false; t.value = 0 })
    await audio.play()
    on.value = true
  } catch {
    missing.value = true
  } finally {
    loading.value = false
  }
}

onBeforeUnmount(() => {
  clearInterval(iv)
  if (audio) { audio.pause(); audio = null }
  if (objectUrl) { URL.revokeObjectURL(objectUrl); objectUrl = null }
})
</script>
