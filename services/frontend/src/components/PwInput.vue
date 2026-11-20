<!-- 비밀번호 입력칸: 오른쪽 눈(처음엔 감긴 눈)을 누르면 순하게 뜬 눈(위 눈꺼풀 + 작은 눈동자)으로 바뀌며 비밀번호가 보입니다. -->
<template>
  <label class="fld pwf" :class="$attrs.class">
    <input v-model="model" :type="show ? 'text' : 'password'" :autocomplete="autocomplete" :placeholder="placeholder" />
    <button type="button" class="pw-eye" :disabled="!model" :aria-label="show ? '비밀번호 숨기기' : '비밀번호 보기'" @click="show = !show">
      <Icon :n="show ? 'eyeopen' : 'eyeclosed'" :s="17" />
    </button>
  </label>
</template>

<script setup>
import { ref, watch } from 'vue'
import Icon from './Icon.vue'
defineOptions({ inheritAttrs: false })
const model = defineModel({ type: String })
defineProps({ autocomplete: String, placeholder: String })
const show = ref(false)
// 입력한 게 없으면 눈을 눌러도 뜨지 않음. 다 지우면 다시 감긴 눈으로
watch(model, (v) => { if (!v) show.value = false })
</script>

<style scoped>
.pwf { padding-right: 6px }
.pw-eye { flex: none; width: 32px; height: 32px; border: 0; border-radius: 6px; background: none; color: var(--ink4); display: inline-flex; align-items: center; justify-content: center; cursor: pointer }
.pw-eye:hover:not(:disabled) { color: var(--ink2); background: var(--seg) }
.pw-eye:disabled { cursor: default; opacity: .5 }
</style>
