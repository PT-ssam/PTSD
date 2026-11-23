// 브라우저에서만 하는 파일 점검. 등록 뒤 서버에서 다시 검사합니다.
export const FORMATS = ['pdf', 'xlsx', 'ppt', 'pptx', 'hwp', 'hwpx', 'doc', 'docx', 'txt', 'md']
export const FORMAT_TEXT = 'PDF, XLSX, PPT, PPTX, HWP, HWPX, DOC, DOCX, TXT, MD'
export const MAX_MB = 400

export const SLOTS = [
  { key: 'rfp', name: 'RFP', req: true, multi: true },
  { key: 'proposal', name: '제안서', req: true }, // 한 파일만 (여러 파일은 RFP만)
  { key: 'qa', name: '예상 Q&A', req: false }, // 발표자료처럼 * 없이. 없으면 AI가 RFP와 제안서로 질문을 만듭니다
  { key: 'deck', name: '참고자료', req: false, multi: true }, // 발표자료 · 보충 자료 등. 키는 예전 그대로 deck
]

const size = (b) => (b >= 1048576 ? `${(b / 1048576).toFixed(1)}MB` : `${Math.max(1, Math.round(b / 1024))}KB`)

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

// 제안 추가 · 수정 모달 폭: 가장 긴 파일 이름에 맞춰 820 ~ 1200px. 자료 칸 두 개가 같은 폭으로 나란히.
const textW = (t) => [...t].reduce((w, ch) => w + (/[\u3131-\uD79D]/.test(ch) ? 13.5 : 7.6), 0)
export function slotModalWidth(files) {
  const longest = Math.max(0, ...Object.values(files).flat().map((f) => textW(f.name || '')))
  return Math.round(Math.min(1200, Math.max(820, (longest + 130) * 2 + 12 + 56)))
}
