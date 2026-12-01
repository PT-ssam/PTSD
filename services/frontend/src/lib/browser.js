// 지금 쓰는 브라우저 (마이크 허용 방법 안내에 씀)
//   inapp(카카오톡 · 네이버 등 앱 안) · brave · whale · samsung · opera · firefox · edge · safari · chrome
const UA = typeof navigator === 'undefined' ? '' : navigator.userAgent
export const browser =
  /KAKAOTALK|NAVER\(|Instagram|FBAN|FBAV|Line\//i.test(UA) ? 'inapp'
  : typeof navigator !== 'undefined' && navigator.brave ? 'brave'
  : /Whale\//.test(UA) ? 'whale'
  : /SamsungBrowser\//.test(UA) ? 'samsung'
  : /OPR\//.test(UA) ? 'opera'
  : /Firefox\//.test(UA) ? 'firefox'
  : /Edg\//.test(UA) ? 'edge'
  : /Chrome\//.test(UA) ? 'chrome'
  : /Safari\//.test(UA) ? 'safari'
  : 'chrome'
