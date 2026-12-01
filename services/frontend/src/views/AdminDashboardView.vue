<template>
  <AppShell :side="false" nav="">
    <div class="admw">
      <div class="mh">
        <div>
          <h1>운영자 대시보드</h1>
          <p class="sub">전체 사용자 · 프로젝트 · 세션 · 비동기 작업 현황을 모니터링합니다.</p>
        </div>
        <div class="actw">
          <button class="btn" :disabled="loading" @click="load">새로고침</button>
          <RouterLink to="/admin/users" class="btn pri">계정 관리</RouterLink>
        </div>
      </div>

      <p v-if="!LIVE" class="note">목업 모드에서는 운영자 대시보드 서버 데이터를 조회하지 않습니다.</p>
      <p v-else-if="err" class="ferr" role="alert">{{ err }} <button class="btn sm" @click="load">다시 시도</button></p>
      <p v-else-if="loading && !overview" class="note" role="status">운영자 현황을 불러오는 중입니다.</p>

      <template v-if="LIVE && overview">
        <div class="kpis">
          <div class="card kpi">
            <span>전체 사용자</span>
            <b>{{ overview.totalUsers }}<small>명</small></b>
            <em>관리자 {{ overview.adminUsers }}명</em>
          </div>
          <div class="card kpi">
            <span>전체 프로젝트</span>
            <b>{{ overview.totalProjects }}<small>건</small></b>
            <em>준비 완료 {{ overview.projectsByStatus?.READY ?? 0 }} · 실패 {{ overview.projectsByStatus?.FAILED ?? 0 }}</em>
          </div>
          <div class="card kpi">
            <span>전체 세션</span>
            <b>{{ overview.totalSessions }}<small>회</small></b>
            <em>평가 완료 {{ overview.sessionsByStatus?.EVALUATED ?? 0 }} · 진행 중 {{ overview.sessionsByStatus?.IN_PROGRESS ?? 0 }}</em>
          </div>
          <div class="card kpi" :class="{ warn: failedJobCount > 0 }">
            <span>실패 작업</span>
            <b>{{ failedJobCount }}<small>건</small></b>
            <em>파싱 {{ overview.parsingJobsByStatus?.FAILED ?? 0 }} · 임베딩 {{ overview.embeddingJobsByStatus?.FAILED ?? 0 }} · 평가 {{ overview.evaluationJobsByStatus?.FAILED ?? 0 }}</em>
          </div>
        </div>

        <section class="sec">
          <h2>최근 실패 작업 <small>{{ overview.recentFailedJobs?.length ?? 0 }}건</small></h2>
          <div class="card tblc">
            <table v-if="overview.recentFailedJobs?.length" class="ut">
              <thead><tr><th>작업 유형</th><th>프로젝트</th><th>에러 코드</th><th>발생 시각</th></tr></thead>
              <tbody>
                <tr v-for="j in overview.recentFailedJobs" :key="`${j.jobType}-${j.jobId}`">
                  <td><span class="tag bad">{{ j.jobType }}</span></td>
                  <td><b>{{ j.projectTitle }}</b> <span class="em">#{{ j.projectId }}</span></td>
                  <td class="mono">{{ j.errorCode }}</td>
                  <td class="dt">{{ j.occurredAt ? fmtMDHM(j.occurredAt) : '-' }}</td>
                </tr>
              </tbody>
            </table>
            <p v-else class="empty">최근 실패한 작업이 없습니다.</p>
          </div>
        </section>

        <section class="sec">
          <h2>최근 수정 프로젝트 <small>최대 50건 · 현재 {{ projects.length }}건</small></h2>
          <div class="card tblc">
            <table v-if="projects.length" class="ut">
              <thead><tr><th>프로젝트</th><th>소유자</th><th>상태</th><th>파일</th><th>세션</th><th>최근 수정</th></tr></thead>
              <tbody>
                <tr v-for="p in projects" :key="p.id">
                  <td><b>{{ p.title }}</b> <span class="em">#{{ p.id }}</span></td>
                  <td>{{ p.ownerName }} <span class="em">({{ p.ownerEmail }})</span></td>
                  <td><span class="tag" :class="statusCls(p.status)">{{ p.status }}</span></td>
                  <td class="dt">{{ p.fileCount }}개</td>
                  <td class="dt">{{ p.sessionCount }}회</td>
                  <td class="dt">{{ fmtMDHM(p.updatedAt) }}</td>
                </tr>
              </tbody>
            </table>
            <p v-else class="empty">등록된 프로젝트가 없습니다.</p>
          </div>
        </section>
      </template>
    </div>
  </AppShell>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { LIVE } from '../lib/mode'
import { admin as adminApi } from '../lib/api'
import { fmtMDHM } from '../lib/store'
import AppShell from '../components/AppShell.vue'

const overview = ref(null)
const projects = ref([])
const loading = ref(false)
const err = ref('')

const failedJobCount = computed(() => {
  if (!overview.value) return 0
  return (overview.value.parsingJobsByStatus?.FAILED ?? 0)
    + (overview.value.embeddingJobsByStatus?.FAILED ?? 0)
    + (overview.value.evaluationJobsByStatus?.FAILED ?? 0)
})

function statusCls(status) {
  if (status === 'READY') return 'ok'
  if (status === 'FAILED') return 'bad'
  return ''
}

async function load() {
  if (!LIVE) return
  loading.value = true
  err.value = ''
  try {
    const [ov, prj] = await Promise.all([adminApi.overview(), adminApi.projects(50)])
    overview.value = ov
    projects.value = prj || []
  } catch (e) {
    err.value = e.message || '운영자 현황을 불러오지 못했습니다.'
  } finally {
    loading.value = false
  }
}

onMounted(load)
</script>

<style scoped>
.admw { max-width: 1120px; margin: 0 auto; padding: 28px 24px 48px }
.mh { display: flex; align-items: flex-end; justify-content: space-between; gap: 16px; margin-bottom: 18px }
.mh h1 { font-size: 22px; font-weight: 800 }
.sub { font-size: 13px; color: var(--ink3); margin-top: 4px }
.actw { display: inline-flex; gap: 8px }
.kpis { display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px; margin-bottom: 24px }
.kpi { padding: 16px 18px }
.kpi span { display: block; font-size: 12px; font-weight: 600; color: var(--ink3) }
.kpi b { display: block; font-size: 28px; font-weight: 800; color: var(--ink); margin: 4px 0 }
.kpi b small { font-size: 13px; font-weight: 600; color: var(--ink3); margin-left: 2px }
.kpi em { font-style: normal; font-size: 12px; color: var(--ink3) }
.kpi.warn { border-color: #f5c2cc }
.kpi.warn b { color: #d92d4b }
.sec { margin-top: 24px }
.sec h2 { font-size: 15px; font-weight: 800; margin-bottom: 10px }
.sec h2 small { font-size: 12px; font-weight: 500; color: var(--ink3); margin-left: 6px }
.tblc { padding: 0; overflow-x: auto }
.ut { width: 100%; border-collapse: collapse; font-size: 13px }
.ut th { text-align: left; font-size: 12px; font-weight: 700; color: var(--ink3); padding: 12px 14px; border-bottom: 1px solid var(--line); white-space: nowrap }
.ut td { padding: 11px 14px; border-bottom: 1px solid var(--line); color: var(--ink2); white-space: nowrap }
.ut tr:last-child td { border-bottom: 0 }
.ut td b { color: var(--ink); font-weight: 700 }
.em { color: var(--ink3); font-size: 12px }
.dt { color: var(--ink3); font-variant-numeric: tabular-nums }
.mono { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px; color: #d92d4b }
.tag { display: inline-block; font-size: 11px; font-weight: 700; padding: 2px 8px; border-radius: 999px; background: var(--chip); color: var(--ink2) }
.tag.ok { background: #eaf7ef; color: #16924f }
.tag.bad { background: #fdecef; color: #d92d4b }
.empty { padding: 22px 16px; text-align: center; font-size: 13px; color: var(--ink3) }
.note { font-size: 13px; color: var(--ink3); margin: 12px 0 }
@media (max-width: 900px) { .kpis { grid-template-columns: repeat(2, 1fr) } }
</style>
