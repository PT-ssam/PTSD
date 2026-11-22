// 예전 '커스텀 모드'(#/p/:id/custom) 주소: 11.16 시안에서는 심사위원 설정이 모달이라 제안 화면에서 그 모달을 연다.
import { enc } from '../api.js';

export function renderCustomPersonas(main, id) {
  location.replace(`#/p/${enc(id)}`);
  import('./judges.js').then((m) => m.openJudgeSetup(id)).catch(() => {});
  return () => {};
}
