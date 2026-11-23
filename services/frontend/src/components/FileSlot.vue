<template>
  <div class="slot" :class="{ bad: errs.length }" @dragover.prevent="drag = true" @dragleave="drag = false" @drop.prevent="onDrop">
    <div class="slh">
      {{ def.name }}<em v-if="def.req">*</em><i v-if="def.hint">{{ def.hint }}</i>
      <span v-if="def.multi && files.length && !lock" class="more" @click="pick"><Icon n="plus" :s="13" :w="2.2" />파일 추가</span>
    </div>
    <div v-if="!files.length" class="se" :class="{ drag }" @click="pick"><Icon n="upload" :s="16" />끌어 놓거나 눌러서 올리기</div>
    <div v-else class="sfs">
      <div v-for="(f, i) in files" :key="f.name + i" class="sf">
        <span class="fi" :class="{ okf: !f.err && !f.upErr && !lock }"><Icon n="file" :s="18" /></span>
        <div class="sfn"><b :title="f.name">{{ f.name }}</b><small>{{ f.meta }}<template v-if="f.state === 'up'"> · 올리는 중</template><template v-else-if="f.state === 'done' && !lock"> · 올림</template></small></div>
        <!-- 백엔드 연결 모드: 올리는 중(f.state up) · 실패(f.upErr) · 올림(done) -->
        <span class="st" :class="{ lk: lock, okf: !f.err && !f.upErr && !lock }">
          <Icon v-if="lock" n="lock" :s="16" /><i v-else-if="f.state === 'up'" class="spin" /><Icon v-else-if="f.err || f.upErr" n="x" :s="16" :w="2.2" /><Icon v-else n="ccheck" :s="18" />
        </span>
        <span v-if="!lock && f.state !== 'up'" class="x2" aria-label="빼기" @click="remove(i)"><Icon n="x" :s="16" /></span>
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

// beforeRemove(item): 이미 서버에 올라간 파일을 뺄 때 부모가 서버에서 취소. false 를 돌려주면 빼지 않음
const props = defineProps({ def: Object, modelValue: Array, lock: Boolean, beforeRemove: Function })
const emit = defineEmits(['update:modelValue'])
const inp = ref(null)
const drag = ref(false)
const files = computed(() => props.modelValue || [])
const errs = computed(() => [...new Set(files.value.flatMap((f) => [f.err, f.upErr && `${f.name}: ${f.upErr}`]).filter(Boolean))])

function pick() { if (!props.lock) inp.value.click() }
async function add(list) {
  if (props.lock || !list.length) return
  // 같은 이름 · 크기의 파일은 한 번만 (서버도 같은 파일을 하나로 봄)
  const same = (a, b) => a.name === b.name && (a.file?.size ?? a.size) === (b.file?.size ?? b.size)
  const fresh = [...list].filter((f, i, arr) => arr.findIndex((g) => same(g, f)) === i && !files.value.some((x) => (x.file ? same(x.file, f) : x.name === f.name)))  // 다시 열어 복원한 줄은 이름으로 비교
  if (!fresh.length) return
  const checked = await Promise.all(fresh.map(check))
  if (props.def.multi) return emit('update:modelValue', [...files.value, ...checked])
  // 한 파일만 받는 칸: 이미 서버에 올라간 파일이 있으면 먼저 취소 (그대로 두면 새 파일이 '이미 등록됨'으로 거절됨)
  const old = files.value[0]
  if (old?.fileId && props.beforeRemove && (await props.beforeRemove(old)) === false) return
  emit('update:modelValue', checked.slice(0, 1))
}
function onPick(e) { add(e.target.files); e.target.value = '' }
function onDrop(e) { drag.value = false; add(e.dataTransfer.files) }
async function remove(i) {
  const f = files.value[i]
  if (props.beforeRemove && f.fileId && (await props.beforeRemove(f)) === false) return
  emit('update:modelValue', files.value.filter((x) => x !== f))
}
</script>

<style scoped>
.st .spin { width: 16px; height: 16px; border-width: 2px }
</style>
