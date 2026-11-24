// v5 시안(팁은 v6 시안 문구로 갱신): 로그인 직후 '오늘의 TIP' 화면(2.6초 뒤 자동으로 닫힘, 누르면 바로 닫힘). 팁은 시안 문구 그대로.
import { h } from '../dom.js';
import { icon } from './icons.js';

export const TIPS = [
  "답변은 결론부터 말하세요.\n근거는 그다음에 하나씩 덧붙이면 됩니다.",
  "근거는 꼭 필요한 것만 고르세요.\n여러 개를 나열하면 핵심이 묻히기 쉽습니다.",
  "\"첫째, 둘째\"처럼 번호를 붙여 말하면\n심사위원이 답변을 따라가기 쉽습니다.",
  "답변 끝에 결론을 한 번 더 짚어 주세요.\n듣는 사람이 정리하기 쉬워집니다.",
  "답변이 길어지면 핵심이 흐려집니다.\n하고 싶은 말을 한 문장으로 먼저 정리해 보세요.",
  "질문받은 내용에만 답하세요.\n묻지 않은 내용까지 꺼내면 새 질문이 생길 수 있습니다.",
  "\"예 / 아니오\"로 물으면\n먼저 예, 아니오로 답하고 설명하세요.",
  "숫자로 답할 수 있으면 숫자로 답하세요.\n설명이 짧고 분명해집니다.",
  "설명이 길어질 때는\n실제 사례 하나를 들어 보세요.",
  "답변에 제안서 쪽수를 함께 말하면\n준비된 사람이라는 인상을 줄 수 있습니다.",
  "질문을 끝까지 듣고 답하세요.\n중간에 끊으면 질문 의도를 놓치기 쉽습니다.",
  "답하기 전에 질문을 한 문장으로 되짚어 보세요.\n질문을 잘못 이해했을 때 바로 바로잡을 수 있습니다.",
  "한 번에 여러 가지를 물으면\n몇 가지인지 먼저 말하고 순서대로 답하세요.",
  "질문이 어느 평가 항목과 닿아 있는지 생각해 보세요.\n답변의 방향을 잡기 쉬워집니다.",
  "모르는 내용은 추측으로 답하지 마세요.\n확인이 필요하다고 말하는 편이 낫습니다.",
  "약점을 짚는 질문은 먼저 인정하세요.\n그다음 보완 계획을 말하면 됩니다.",
  "공격적인 질문일수록\n말하는 속도를 늦춰 보세요.",
  "가격 질문에는 금액과 함께\n산정 근거를 말하세요.",
  "일정이 빠듯하다는 지적에는\n위험 요소와 대응 방안을 함께 말하세요.",
  "\"그건 불가능합니다\"보다\n\"이런 조건이면 가능합니다\"가 좋습니다.",
  "같은 질문이 다시 나오면\n앞의 답이 충분했는지 되짚어 보세요.",
  "꼬리질문이 계속되면\n핵심 근거 하나로 짧게 정리하세요.",
  "\"아마\", \"일단\" 같은 말을 줄여 보세요.\n답변이 한결 또렷하게 들립니다.",
  "답하기 전 1~2초 멈춰도 괜찮습니다.\n급하게 시작하면 답이 길어지기 쉽습니다.",
  "\"좋은 질문 감사합니다\"는 한 번이면 충분합니다.\n매번 하면 답변이 늘어집니다.",
  "예상 질문은 평가 항목별로 나눠 준비하세요.\n빠진 항목이 한눈에 보입니다.",
  "제안서에서 약한 부분부터 연습해 보세요.\n어려운 질문이 나와도 덜 당황합니다.",
  "답변을 소리 내어 연습하세요.\n머릿속 답과 입으로 나온 답은 다릅니다.",
  "연습한 녹음을 다시 들어 보세요.\n직접 들어야 고칠 점이 보입니다.",
  "같은 답을 짧은 버전과 긴 버전으로\n둘 다 연습해 두면 시간에 맞춰 조절하기 쉽습니다.",
  "까다로운 위원과도 연습해 보세요.\n실제 발표에서 덜 당황합니다.",
  "발표 전날에는 새 내용을 외우기보다\n자주 막혔던 질문을 다시 보세요.",
  "점수보다 피드백을 먼저 보세요.\n다음 회차에 고칠 점이 보입니다."
];

export function showWelcome(root = document.body) {
  const lines = TIPS[Math.floor(Math.random() * TIPS.length)].split('\n');
  let timer = 0;
  const close = () => { clearTimeout(timer); el.classList.add('out'); setTimeout(() => el.remove(), 350); };
  const C = 2 * Math.PI * 54;
  const ring = `<svg class="wl-ring" viewBox="0 0 120 120" aria-hidden="true"><circle cx="60" cy="60" r="54" class="bg"/><circle cx="60" cy="60" r="54" class="fg" style="stroke-dasharray:${C.toFixed(1)};stroke-dashoffset:${C.toFixed(1)}"/></svg>`;
  const mark = h('div', { class: 'wl-mark' }, h('span', { class: 'wl-bot' }, icon('bulb', 44, 1.8)), h('span', { class: 'wl-bang', 'aria-hidden': 'true', text: '!' }));
  mark.insertAdjacentHTML('afterbegin', ring);
  const el = h('div', { class: 'wl', role: 'dialog', 'aria-label': '오늘의 TIP', onclick: close },
    h('div', { class: 'wl-in' }, mark, h('p', { class: 'wl-lab', text: '오늘의 TIP' }),
      h('p', { class: 'wl-tip' }, ...lines.map((t) => h('span', { text: t })))));
  root.append(el);
  timer = setTimeout(close, 2600);
  return close;
}
