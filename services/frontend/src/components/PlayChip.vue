<!-- 녹음 재생: 재생 아이콘 + 길이(예: 0:24). 실제 서비스에서는 녹음 파일을 재생합니다. -->
<template>
  <span class="play" :class="{ playing: on }" @click.stop="toggle"><Icon :n="on ? 'pause' : 'play'" :s="11" />{{ label }}</span>
</template>
<script setup>
import { computed, onBeforeUnmount, ref } from 'vue'
import Icon from './Icon.vue'
const props = defineProps({ sec: { type: Number, default: 0 }, text: { type: String, default: '' } })
const on = ref(false)
const t = ref(0)
let iv = 0
const fmt = (s) => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`
const label = computed(() => (props.text ? props.text : props.sec ? (on.value ? `${fmt(t.value)} / ${fmt(props.sec)}` : fmt(props.sec)) : ''))
function toggle() {
  on.value = !on.value
  clearInterval(iv)
  if (on.value) iv = setInterval(() => { if (++t.value >= (props.sec || 30)) { on.value = false; t.value = 0; clearInterval(iv) } }, 1000)
}
onBeforeUnmount(() => clearInterval(iv))
</script>
