export function documentProgress(project) {
  const total = project.uploadedFileCount ?? 0
  if (!total || typeof project.fileIndexingEnabled !== 'boolean') {
    return { percent: null, complete: false }
  }

  const stages = [project.parsedFileCount, project.embeddedFileCount]
  if (project.fileIndexingEnabled) stages.push(project.indexedFileCount)

  const completed = stages.reduce((sum, count) => sum + Math.min(total, count ?? 0), 0)
  const possible = total * stages.length
  return { percent: Math.floor(completed / possible * 100), complete: completed === possible }
}

export function fileStageLabel(project) {
  const total = project.uploadedFileCount
  if (!total) return ''
  const stages = [`업로드 ${total}/${total}`, `파싱 ${project.parsedFileCount}/${total}`]
  if (typeof project.fileIndexingEnabled === 'boolean') {
    stages.push(`임베딩 ${project.embeddedFileCount}/${total}`)
    if (project.fileIndexingEnabled) stages.push(`적재 ${project.indexedFileCount}/${total}`)
  }
  return stages.join(' · ')
}
