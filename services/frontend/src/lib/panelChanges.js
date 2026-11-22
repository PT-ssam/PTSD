import { request } from './api.js'

import { affinityCodeOf } from './panel.js'

const questionFields = ['personaId', 'key', 'sub', 'rank']
export function sameQuestionPanel(saved, edited) {
  return saved.length === edited.length && saved.every((seat, i) =>
    (affinityCodeOf(seat) ?? seat.stance) === (affinityCodeOf(edited[i]) ?? edited[i].stance) &&
    questionFields.every(field => seat[field] === edited[i][field]))
}

function serverId(value) {
  return typeof value === 'string' ? /^[1-9]\d*$/.test(value) : Number.isSafeInteger(value) && value > 0
}

export async function savePanelAvatars(project, edited, live) {
  const prep = project.prep
  const changes = edited.map((seat, i) => ({ saved: prep.panel[i], avatarId: seat.avatarId }))
    .filter(({ saved, avatarId }) => saved.avatarId !== avatarId)
  const remote = live && changes.length && (prep.personaSetId != null || project.projectId != null ||
    prep.panel.some(seat => seat.personaId != null))
  if (remote && !(serverId(project.projectId) && serverId(prep.personaSetId) &&
    changes.every(({ saved }) => serverId(saved.personaId)))) {
    throw new Error('아바타를 저장할 프로젝트와 심사위원 구성 정보를 확인할 수 없습니다.')
  }
  for (const { saved, avatarId } of changes) {
    if (remote) {
      const path = `/project/${project.projectId}/persona-sets/${prep.personaSetId}/members/${saved.personaId}/avatar`
      const revision = await request('POST', path, { body: { avatarId } })
      if (!serverId(revision?.personaSetId)) throw new Error('새 심사위원 구성 ID를 확인할 수 없습니다.')
      prep.personaSetId = revision.personaSetId
    }
    saved.avatarId = avatarId
  }
}
