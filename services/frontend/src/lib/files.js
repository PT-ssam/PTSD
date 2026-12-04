// 브라우저에서만 하는 파일 점검. 등록 뒤 서버에서 다시 검사합니다.
export const FORMATS = ['pdf', 'xlsx', 'ppt', 'pptx', 'hwp', 'hwpx', 'doc', 'docx', 'txt', 'md']
export const FORMAT_TEXT = 'PDF, XLSX, PPT, PPTX, HWP, HWPX, DOC, DOCX, TXT, MD'
export const MAX_MB = 400

export const SLOTS = [
  { key: 'rfp', name: 'RFP', req: true, multi: true, max: 5 },
  { key: 'proposal', name: '제안서', req: true, multi: true, max: 5 },
  { key: 'qa', name: '예상 Q&A', req: false, max: 1 },
  { key: 'deck', name: '참고자료', req: false, multi: true, max: 5 },
]

export function canCompleteFiles(files) {
  return SLOTS.every(({ key, req, max }) => {
    const rows = files[key] || []
    const legacy = (key === 'rfp' || key === 'deck') &&
      rows.every(row => row.fileId != null && (row.state === 'done' || row.file))
    return rows.length >= Number(req) && (rows.length <= max || legacy) && rows.every(row => !row.err && row.state !== 'reselect')
  })
}

const size = (b) => (b >= 1048576 ? `${(b / 1048576).toFixed(1)}MB` : `${Math.max(1, Math.round(b / 1024))}KB`)

export function restoredFile({ originalName, fileSize, fileId, status }) {
  const ext = originalName.split('.').pop().toUpperCase()
  return { name: originalName, size: fileSize, fileId, meta: `${ext} · ${size(fileSize)}`,
    state: status === 'UPLOADED' ? 'done' : 'reselect' }
}

export function rejectReservationRetry(item) {
  Object.assign(item, { state: 'reselect', file: null,
    upErr: '기존 예약에 이 파일을 올릴 수 없습니다. 같은 원본을 다시 선택하거나 미완료 파일을 빼 주세요.' })
  return false
}

export function applyUploadResult(rows, item, response) {
  if (item.fileId != null && item.fileId !== response.fileId) return rejectReservationRetry(item)
  const uploaded = restoredFile(response)
  const duplicate = rows.find(row => row !== item && row.fileId === uploaded.fileId)
  if (duplicate) Object.assign(duplicate, uploaded, { file: null, upErr: null })
  Object.assign(item, uploaded, { file: null, upErr: null })
  return true
}

async function encryptedPdf(file) {
  const tail = await file.slice(Math.max(0, file.size - 4096)).text()
  const head = await file.slice(0, 4096).text()
  return /\/Encrypt\s/.test(tail) || /\/Encrypt\s/.test(head)
}

export async function check(file) {
  const ext = (file.name.split('.').pop() || '').toLowerCase()
  // file: 실제 파일 (백엔드 연결 모드에서 올릴 때 씀)
  const out = { name: file.name, meta: `${ext.toUpperCase()} · ${size(file.size)}`, err: null, file }
  if (!FORMATS.includes(ext)) out.err = `지원하지 않는 형식입니다.\n${FORMAT_TEXT}로 올려 주세요.`
  else if (file.size > MAX_MB * 1048576) out.err = `파일이 ${MAX_MB}MB를 넘습니다.\n나눠서 올리거나 용량을 줄여 주세요.`
  else if (file.size === 0) out.err = '빈 파일입니다.\n내용이 있는 파일을 올려 주세요.'
  else if (ext === 'pdf' && (await encryptedPdf(file))) out.err = '암호가 걸린 PDF는 읽을 수 없습니다.\n암호를 풀고 다시 올려 주세요.'
  return out
}


