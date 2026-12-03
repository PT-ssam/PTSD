<!-- 시트형 화면의 홈: 카드 대신 스프레드시트처럼 보이는 목록.
     열 이름(A, B, C…) · 행 번호 · 셀 선택 · 수식 입력줄 · 아래 시트 탭. 기본 화면에서는 ProposalCard 를 씁니다. -->
<template>
  <div class="gs">
    <!-- 수식 입력줄: 선택한 셀 주소와 내용 -->
    <div class="gs-fx">
      <span class="gs-name">{{ selName }}</span>
      <span class="gs-fxi">fx</span>
      <span class="gs-fxv">{{ selText }}</span>
    </div>

    <div class="gs-wrap">
      <table class="gs-t">
        <colgroup>
          <col style="width:46px" /><col style="width:240px" /><col style="width:96px" /><col style="width:72px" />
          <col style="width:190px" /><col style="width:72px" /><col v-for="m in METRICS" :key="m" style="width:74px" /><col style="width:300px" />
        </colgroup>
        <thead>
          <tr>
            <th class="gs-corner" />
            <th v-for="(l, c) in LETTERS" :key="l" :class="{ on: sel.c === c }">{{ l }}</th>
          </tr>
        </thead>
        <tbody>
          <!-- 1행: 머리글 -->
          <tr class="gs-head">
            <th class="gs-rn" :class="{ on: sel.r === 0 }">1</th>
            <td v-for="(h, c) in HEADERS" :key="h" :class="cellCls(0, c)" @click="pick(0, c, h)">{{ h }}</td>
          </tr>
          <tr v-for="(r, i) in rows" :key="r.p.id">
            <th class="gs-rn" :class="{ on: sel.r === i + 1 }">{{ i + 2 }}</th>
            <td :class="cellCls(i + 1, 0)" @click="pick(i + 1, 0, r.p.name)"><a class="gs-link" @click.stop="pick(i + 1, 0, r.p.name); openProposal(router, r.p)">{{ r.p.name }}</a></td>
            <td :class="cellCls(i + 1, 1, 'c')" @click="pick(i + 1, 1, r.date)">{{ r.date }}</td>
            <td :class="[cellCls(i + 1, 2, 'c'), { hot: r.dd.n <= 3 && r.dd.n >= 0 }]" @click="pick(i + 1, 2, r.dd.label)">{{ r.dd.label || '' }}</td>
            <td :class="[cellCls(i + 1, 3), { hl: r.st.hl }]" @click="pick(i + 1, 3, r.st.t)">{{ r.st.t }}</td>
            <td :class="cellCls(i + 1, 4, 'n')" @click="pick(i + 1, 4, r.p.sessions.length)">{{ r.p.sessions.length || '' }}</td>
            <td v-for="(m, k) in METRICS" :key="m" :class="[cellCls(i + 1, 5 + k, 'n'), { lo: r.res && r.res.metrics[k] != null && r.res.metrics[k] < LOW }]"
              @click="pick(i + 1, 5 + k, r.res ? r.res.metrics[k] ?? '-' : '')">{{ r.res ? f1(r.res.metrics[k]) : '' }}</td>
            <td :class="cellCls(i + 1, 9)" class="gs-act" @click="pick(i + 1, 9, '')">
              <template v-if="r.p.run"><button class="gs-b pri" @click.stop="emit('resume', r.p)">이어서 하기</button></template>
              <template v-else-if="r.p.status === 'nofiles'"><button class="gs-b pri" @click.stop="openAdd(r.p.id)">자료 등록</button></template>
              <template v-else-if="r.p.status === 'analyzing'"><span class="mut">분석 중…</span></template>
              <template v-else-if="r.gen"><button class="gs-b" @click.stop="router.push(`/proposals/${r.p.id}/report`)">진행 보기</button></template>
              <template v-else>
                <button v-if="r.p.sessions.length" class="gs-b" @click.stop="router.push(`/proposals/${r.p.id}/dashboard`)">기록</button>
                <button class="gs-b pri" @click.stop="router.push(`/proposals/${r.p.id}/ready`)">{{ nextNo(r.p) }}회차 시작</button>
              </template>
              <button class="gs-b" @click.stop="emit('edit', r.p)">수정</button>
              <button class="gs-b red" @click.stop="emit('remove', r.p)">삭제</button>
            </td>
          </tr>
          <!-- 빈 행: 시트처럼 아래로 이어지는 칸 -->
          <tr v-for="n in EMPTY" :key="'e' + n" class="gs-empty">
            <th class="gs-rn">{{ rows.length + 1 + n }}</th>
            <td v-for="c in LETTERS.length" :key="c" />
          </tr>
        </tbody>
      </table>
    </div>

    <!-- 아래 시트 탭 -->
    <div class="gs-tabs">
      <span class="gs-add" aria-label="제안 추가" @click="openAdd()">＋</span>
      <span class="gs-tab on">내 제안</span>
      <span class="gs-note">점수: 가장 최근 회차 · 10점 만점 · {{ LOW }}점 미만 빨간색</span>
    </div>
  </div>
</template>

<script setup>
import { computed, reactive } from 'vue'
import { useRouter } from 'vue-router'
import { sorted, dday, fmtDate, statusLine, generating, nextNo, openAdd, openProposal } from '../lib/store'
import { sessionResult, LOW, f1 } from '../lib/scoring'
import { METRICS } from '../lib/templates'

const emit = defineEmits(['edit', 'remove', 'resume'])
const router = useRouter()
const HEADERS = ['제안명', '발표일', '남은 날', '상태', '연습(회)', ...METRICS, '작업']
const LETTERS = HEADERS.map((_, i) => String.fromCharCode(65 + i))
const EMPTY = 8

const rows = computed(() => sorted().map((p) => {
  const done = p.sessions.filter((s) => s.report >= 100)
  const last = done.at(-1)
  return { p, date: p.date ? fmtDate(p.date) : '미정', dd: dday(p.date), st: statusLine(p), gen: generating(p), res: last && sessionResult(p, last.no) }
}))

// 셀 선택
const sel = reactive({ r: -1, c: -1, v: '' })
function pick(r, c, v) { Object.assign(sel, { r, c, v: v ?? '' }) }
const selName = computed(() => (sel.r < 0 ? '' : LETTERS[sel.c] + (sel.r + 1)))
const selText = computed(() => String(sel.v))
const cellCls = (r, c, align) => ({ sel: sel.r === r && sel.c === c, c: align === 'c', n: align === 'n' })
</script>

<style scoped>
.gs { display: flex; flex-direction: column; border: 1px solid #dadce0; background: #fff; font-family: Arial, "Malgun Gothic", "Apple SD Gothic Neo", sans-serif }
/* 수식 입력줄 */
.gs-fx { display: flex; align-items: center; height: 30px; border-bottom: 1px solid #dadce0; font-size: 13px; color: #202124 }
.gs-name { width: 92px; height: 100%; display: flex; align-items: center; padding: 0 10px; border-right: 1px solid #dadce0; color: #3c4043 }
.gs-fxi { width: 34px; text-align: center; font-style: italic; color: #80868b; border-right: 1px solid #dadce0; height: 100%; display: flex; align-items: center; justify-content: center; font-family: Georgia, serif }
.gs-fxv { padding: 0 10px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis }
/* 격자 */
.gs-wrap { overflow: auto }
.gs-t { border-collapse: collapse; table-layout: fixed; font-size: 13px; color: #202124 }
.gs-t th, .gs-t td { border: 1px solid #e2e3e3 !important; height: 26px; padding: 0 6px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis }
.gs-t thead th { background: #f8f9fa !important; color: #5f6368 !important; font-weight: 400 !important; text-align: center; border-color: #c0c0c0 #e2e3e3 #c0c0c0 #e2e3e3 !important; height: 22px; font-size: 12px }
.gs-t thead th.on { background: #d3e3fd !important; color: #041e49 !important; font-weight: 700 !important }
.gs-corner { background: #f8f9fa }
.gs-rn { background: #f8f9fa !important; color: #5f6368 !important; font-weight: 400 !important; text-align: center !important; font-size: 12px; border-right-color: #c0c0c0 !important }
.gs-rn.on { background: #d3e3fd !important; color: #041e49 !important; font-weight: 700 !important }
.gs-t td { cursor: cell }
.gs-t td.c { text-align: center }
.gs-t td.n { text-align: right }
.gs-t td.sel { outline: 2px solid #1a73e8; outline-offset: -2px; position: relative; z-index: 1 }
.gs-head td { font-weight: 700; background: #fff }
.gs-link { color: #1155cc; text-decoration: underline; cursor: pointer }
.hot { color: #d93025; font-weight: 700 }
.hl { color: #1a73e8 }
.lo { color: #d93025; font-weight: 700 }
.mut { color: #80868b }
.gs-act { overflow: visible !important }
.gs-b { height: 20px; padding: 0 8px; margin-right: 3px; border: 1px solid #dadce0; border-radius: 10px; background: #fff; color: #3c4043; font-size: 12px; cursor: pointer; font-family: inherit }
.gs-b:hover { background: #f1f3f4 }
.gs-b.pri { background: #c2e7ff; border-color: #c2e7ff; color: #001d35 }
.gs-b.red { color: #b3261e }
.gs-empty td { cursor: cell }
/* 시트 탭 */
.gs-tabs { display: flex; align-items: center; gap: 4px; height: 38px; padding: 0 8px; background: #f9fbfd; border-top: 1px solid #dadce0; font-size: 13px }
.gs-add { width: 28px; height: 28px; display: flex; align-items: center; justify-content: center; border-radius: 50%; color: #3c4043; cursor: pointer; font-size: 16px }
.gs-add:hover { background: #e8eaed }
.gs-tab { padding: 6px 14px; border-radius: 4px 4px 0 0; color: #3c4043 }
.gs-tab.on { background: #e1e9f7; color: #0b57d0; font-weight: 700 }
.gs-note { margin-left: auto; font-size: 12px; color: #80868b }
</style>
