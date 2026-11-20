<template>
  <div class="slot" :class="{ bad: errs.length }" @dragover.prevent="drag = true" @dragleave="drag = false" @drop.prevent="onDrop">
    <div class="slh">
      {{ def.name }}<em v-if="def.req">*</em><i v-if="def.hint">{{ def.hint }}</i>
      <span v-if="def.multi && files.length && !lock" class="more" @click="pick"><Icon n="plus" :s="13" :w="2.2" />파일 추가</span>
    </div>
    <div v-if="!files.length" class="se" :class="{ drag }" @click="pick"><Icon n="upload" :s="16" />끌어 놓거나 눌러서 올리기</div>
    <div v-else class="sfs">
      <div v-for="(f, i) in files" :key="f.name + i" class="sf">
        <span class="fi" :class="{ okf: !f.err && !lock }"><Icon n="file" :s="18" /></span>
        <div class="sfn"><b :title="f.name">{{ f.name }}</b><small>{{ f.meta }}</small></div>
        <span class="st" :class="{ lk: lock, okf: !f.err && !lock }">
          <Icon v-if="lock" n="lock" :s="16" /><Icon v-else-if="f.err" n="x" :s="16" :w="2.2" /><Icon v-else n="ccheck" :s="18" />
        </span>
        <span v-if="!lock" class="x2" aria-label="빼기" @click="remove(i)"><Icon n="x" :s="16" /></span>
      </div>
    </div>
    <p v-for="(e, i) in errs" :key="i" class="em" style="white-space:pre-line">{{ e }}</p>
    <input ref="inp" type="file" :multiple="def.multi" @change="onPick" />
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { check } from '../lib/files'
import Icon from './Icon.vue'

const props = defineProps({ def: Object, modelValue: Array, lock: Boolean })
const emit = defineEmits(['update:modelValue'])
const inp = ref(null)
const drag = ref(false)
const files = computed(() => props.modelValue || [])
const errs = computed(() => [...new Set(files.value.filter((f) => f.err).map((f) => f.err))])

function pick() { if (!props.lock) inp.value.click() }
async function add(list) {
  if (props.lock || !list.length) return
  const checked = await Promise.all([...list].map(check))
  emit('update:modelValue', props.def.multi ? [...files.value, ...checked] : checked.slice(0, 1))
}
function onPick(e) { add(e.target.files); e.target.value = '' }
function onDrop(e) { drag.value = false; add(e.dataTransfer.files) }
function remove(i) { emit('update:modelValue', files.value.filter((_, j) => j !== i)) }
</script>
