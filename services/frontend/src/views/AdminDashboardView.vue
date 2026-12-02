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

      <p v-if="!LIVE" class="note">시안(목업)에서는 예시 데이터로 보여 줍니다.</p>
      <p v-if="err" class="ferr" role="alert">{{ err }} <button class="btn sm" @click="load">다시 시도</button></p>
      <p v-else-if="loading && !overview" class="note" role="status">운영자 현황을 불러오는 중입니다.</p>

      <template v-if="overview">
        <div class="kpis">
          <div class="card kpi">
            <span>전체 사용자</span>
            <b>{{ overview.totalUsers }}<small>인</small></b>
            <em>관리자 {{ overview.adminUsers }}인</em>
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
              <thead><tr><th>작업 유형</th><th>프로젝트</th><th>실패 이유</th><th>발생 시각</th></tr></thead>
              <tbody>
                <tr v-for="j in overview.recentFailedJobs" :key="`${j.jobType}-${j.jobId}`">
                  <td><span class="tag bad">{{ jobLabel(j.jobType) }}</span></td>
                  <td><b>{{ j.projectTitle }}</b> <span class="em">#{{ j.projectId }}</span></td>
                  <td class="fwhy" :title="j.errorCode || ''">{{ failReason(j.errorCode) }}</td>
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
                <template v-for="p in projects" :key="p.id">
                <tr :class="{ failrow: p.status === 'FAILED' }">
                  <td><b>{{ p.title }}</b> <span class="em">#{{ p.id }}</span></td>
                  <td>{{ p.ownerName }} <span class="em">({{ p.ownerEmail }})</span></td>
                  <td><span class="tag" :class="statusCls(p.status)"><i />{{ STATUS_KO[p.status] || p.status }}</span></td>
                  <td class="dt">{{ p.fileCount }}개</td>
                  <td class="dt">{{ p.sessionCount }}회</td>
                  <td class="dt">{{ fmtMDHM(p.updatedAt) }}</td>
                </tr>
                <!-- 실패한 프로젝트: 왜 실패했는지 (최근 실패 작업에서 찾음) -->
                <tr v-if="p.status === 'FAILED'" class="whyrow"><td colspan="6">
                  <div class="whybox" :title="failOf(p.id)?.errorCode || ''">
                    <b>{{ failOf(p.id) ? `${jobLabel(failOf(p.id).jobType)} 실패` : '실패 이유' }}</b>
                    <span>{{ failOf(p.id) ? failReason(failOf(p.id).errorCode) : '기록이 없습니다. (최근 실패 작업 목록에 이 프로젝트가 없음)' }}</span>
                  </div>
                </td></tr>
                </template>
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
import { failReason, jobLabel } from '../lib/failReasons'

const STATUS_KO = { READY: '준비 완료', PROCESSING: '분석 중', UPLOADING: '파일 대기', FAILED: '실패' }
// 프로젝트의 가장 최근 실패 작업
const failOf = (id) => (overview.value?.recentFailedJobs || []).filter((j) => String(j.projectId) === String(id)).sort((a, b) => String(b.occurredAt).localeCompare(String(a.occurredAt)))[0]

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
  if (status === 'PROCESSING') return 'run'
  return ''
}

// 시안(목업)용 예시 데이터
function sample() {
  const t = (h) => new Date(Date.now() - h * 3600e3).toISOString()
  overview.value = {
    totalUsers: 12, adminUsers: 2, totalProjects: 6, projectsByStatus: { READY: 3, PROCESSING: 1, FAILED: 2 },
    totalSessions: 41, sessionsByStatus: { EVALUATED: 37, IN_PROGRESS: 1 },
    parsingJobsByStatus: { FAILED: 1 }, embeddingJobsByStatus: { FAILED: 1 }, evaluationJobsByStatus: { FAILED: 0 },
    recentFailedJobs: [
      { jobType: 'PARSING', jobId: 31, projectId: 105, projectTitle: '☆☆도 교통 빅데이터', errorCode: 'DOCUMENT_PARSE_FAILED', occurredAt: t(2) },
      { jobType: 'EMBEDDING', jobId: 18, projectId: 104, projectTitle: '▽▽공사 시설 관리', errorCode: 'EMBEDDING_FAILED', occurredAt: t(26) },
    ],
  }
  projects.value = [
    { id: 106, title: '□□청 민원 AI 상담', ownerName: '이서연', ownerEmail: 'user1@ptsd.demo', status: 'PROCESSING', fileCount: 5, sessionCount: 0, updatedAt: t(0.3) },
    { id: 105, title: '☆☆도 교통 빅데이터', ownerName: '박지훈', ownerEmail: 'user2@ptsd.demo', status: 'FAILED', fileCount: 3, sessionCount: 0, updatedAt: t(2) },
    { id: 101, title: '○○공단 차세대 데이터 플랫폼', ownerName: '김한솔', ownerEmail: 'admin1@ptsd.demo', status: 'READY', fileCount: 4, sessionCount: 21, updatedAt: t(5) },
    { id: 104, title: '▽▽공사 시설 관리', ownerName: '최민준', ownerEmail: 'user3@ptsd.demo', status: 'FAILED', fileCount: 2, sessionCount: 0, updatedAt: t(26) },
    { id: 102, title: '△△시 스마트시티 통합관제', ownerName: '이서연', ownerEmail: 'user1@ptsd.demo', status: 'READY', fileCount: 3, sessionCount: 12, updatedAt: t(30) },
    { id: 103, title: '◇◇원 클라우드 전환', ownerName: '박지훈', ownerEmail: 'user2@ptsd.demo', status: 'READY', fileCount: 3, sessionCount: 8, updatedAt: t(52) },
  ]
}

async function load() {
  if (!LIVE) return sample()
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
.ut th { text-align: center; font-size: 12px; font-weight: 700; color: var(--ink3); padding: 11px 12px; border-bottom: 1px solid var(--line); white-space: nowrap; background: var(--soft) }
.ut td { text-align: center; vertical-align: middle; padding: 13px 12px; line-height: 1.45; border-bottom: 1px solid var(--line); color: var(--ink2); white-space: nowrap }
.ut tr:last-child td { border-bottom: 0 }
.ut td b { color: var(--ink); font-weight: 700 }
.em { color: var(--ink3); font-size: 12px }
.dt { color: var(--ink3); font-variant-numeric: tabular-nums }
/* 상태 배지: 점 + 글자, 높이 고정(아래 여백 없음) */
.tag { display: inline-flex; flex-direction: row; align-items: center; justify-content: center; gap: 5px; height: 22px; padding: 0 9px; border-radius: 6px; font-size: 11.5px; font-weight: 700; line-height: 1; vertical-align: middle; background: var(--seg); color: var(--ink2) }
.tag i { width: 6px; height: 6px; border-radius: 50%; background: currentColor; flex: none }
.tag.ok { background: var(--okBg); color: var(--ok) }
.tag.bad { background: var(--badBg); color: var(--bad) }
.tag.run { background: var(--chip); color: var(--chipT) }
.fwhy { white-space: normal !important; max-width: 420px; text-align: left !important; color: var(--ink) !important } /* 실패 이유 칸 (오류 코드는 마우스를 올리면) */
.failrow td { border-bottom: 0; padding-bottom: 6px }
/* 실패한 프로젝트 아래: 연한 빨강 상자 한 줄 (라벨 + 이유) */
.whyrow td { padding: 0 12px 13px; text-align: left; white-space: normal }
.whybox { display: flex; align-items: baseline; gap: 10px; padding: 8px 12px; border-radius: 8px; background: color-mix(in srgb, var(--badBg) 70%, var(--card)); font-size: 12.5px; line-height: 1.5 }
.whybox b { flex: none; color: var(--bad); font-weight: 700 }
.whybox span { color: var(--ink2) }
.empty { padding: 22px 16px; text-align: center; font-size: 13px; color: var(--ink3) }
.note { font-size: 13px; color: var(--ink3); margin: 12px 0 }
@media (max-width: 900px) { .kpis { grid-template-columns: repeat(2, 1fr) } }
</style>
