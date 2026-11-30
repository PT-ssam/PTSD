<!-- 헤더가 있는 모달 -->
<template>
  <Teleport to="body">
    <div v-show="!hidden" class="dim" :class="{ swap }" @click="emit('close')" />
    <div v-show="!hidden" class="modal" :class="{ big, swap }" :style="{ width: width + 'px' }" role="dialog" aria-modal="true">
      <div class="mhd">
        <span class="tile"><Icon :n="icon" :s="18" /></span>
        <div style="flex:1;min-width:0"><b>{{ title }}</b><small v-if="sub">{{ sub }}</small></div>
        <slot name="head" />
        <span class="x" @click="emit('close')"><Icon n="x" :s="20" /></span>
      </div>
      <div class="mbd" :class="bodyClass"><slot /></div>
      <div v-if="$slots.foot" class="mft"><slot name="foot" /></div>
    </div>
  </Teleport>
</template>

<script setup>
import { onBeforeUnmount } from 'vue'
import Icon from './Icon.vue'
import { modalOpened, markModalClose } from '../lib/modalSwap'
const swap = modalOpened()
onBeforeUnmount(markModalClose)
// hidden: 다른 창을 잠깐 위에 띄울 때 이 창을 지우지 않고 숨겨 둠(돌아올 때 다시 그리지 않아 깜빡임이 없음)
defineProps({ title: String, sub: String, icon: { type: String, default: 'file' }, width: { type: Number, default: 560 }, big: Boolean, bodyClass: String, hidden: Boolean })
const emit = defineEmits(['close'])
</script>
