"""제안별 용어 사전(용어 사전): 문서에서 뽑은 고유명사 · 약어 · 요구사항 ID · 수치 용어로 최종 STT를 돕는다.

1. 추출(``extract_terms``): RFP · 제안서 · 예상 Q&A 원문에서 정규식 + 빈도로 뽑는다(LLM 호출 없음, 실패 지점 없음).
   - id: 요구사항 ID(SER-004, REQ-SEC-001)        - acronym: 영문 약어 · 제품명(BGE-M3, MariaDB, EKS)
   - number: 숫자+단위(152량, 99.5%, 3개월)         - phrase/noun: 문서에 2번 이상 나온 한국어 복합명사 · 2어절 구
   점수 = 빈도 × 종류 가중치(id 3 · acronym 2 · phrase 1.5 · noun/number 1)로 줄 세워 상위 MAX_AUTO_TERMS개만 둔다.
   교정 가드용으로 문서에 나온 한글 어휘(vocab)도 함께 저장한다.
2. 힌트(``hotword_prompt``): faster-whisper ``hotwords``(없으면 ``initial_prompt``)에 넣을 용어 문자열. 토큰 예산 안에서
   점수 순으로 채운다. 숫자 용어는 넣지 않는다(실험에서 문서 수치가 전사에 끼어드는 일이 있었음).
   기본값은 끔(PTSSAM_STT_HOTWORDS=on 으로 켬): 실녹음 28건에서 CER 3.5% → 8.7%로 나빠졌다(긴 답변 뒷부분 잘림 · 반복,
   58량 → 152량 같은 수치 바뀜). 합성음에서는 4.3% → 3.6%로 좋아졌다. 교정(3)은 기본으로 켠다.
3. 교정(``correct_transcript``): 전사에서 용어와 거의 같은 구간만 보수적으로 바꾼다.
   - 띄어쓰기 변형(레이크 하우스 → 레이크하우스), 영문 대소문자 · 띄어쓰기 · 하이픈 변형(Maria DB → MariaDB)
   - 한글로 읽은 약어 · ID(에스이알 공공사 → SER-004)는 글자 단위로 정확히 풀릴 때만 바꾼다.
   - 한글 오인식(정함성 → 정합성)은 한 단어 용어와 자모 가중 편집거리가 아주 가까울 때만 바꾼다. 문서에 그대로 나오는 단어,
     동사 · 어미로 끝나는 구간, 숫자가 든 용어는 건드리지 않는다. 숫자 값은 어떤 경우에도 바꾸지 않는다.
4. 저장: ``lab_term_dictionary``(제안별 용어, source auto|user, 지운 자동 용어는 hidden으로 남겨 재분석 때 되살아나지
   않게 함)와 ``lab_term_vocab``(문서 어휘, 사전을 만들었다는 표시 겸용). 분석 전에 만들어진 제안은 처음 쓸 때 만든다.
"""
from __future__ import annotations

import json
import logging
import re
import sqlite3
import unicodedata
import uuid
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from functools import lru_cache
from typing import Callable, Iterable, Sequence

from . import lab_store

logger = logging.getLogger('ptssam.terms')

MAX_AUTO_TERMS = 200          # 자동 추출 상한(점수 순)
MAX_TOTAL_TERMS = 400         # 사용자 추가 포함 전체 상한
MAX_VOCAB = 30000             # 교정 가드용 문서 어휘 상한(빈도 순)
TERM_MAX_LEN = 60
HOTWORD_TOKEN_BUDGET = 200    # Whisper는 프롬프트를 223토큰에서 자른다(max_length 448 // 2 - 1)
JUDGE_TERM_LIMIT = 80
JUDGE_TERM_CHARS = 1500
SOURCES = ('auto', 'user')
KIND_WEIGHT = {'id': 3.0, 'acronym': 2.0, 'phrase': 1.5, 'noun': 1.0, 'number': 1.0}
KIND_CAP = {'number': 40, 'phrase': 60}

# ---------------------------------------------------------------- 추출

_PARTICLES = sorted('은 는 이 가 을 를 의 에 에서 으로 로 와 과 도 만 까지 부터 에게 이나 나 이며 이고 이다 이라 라는 이라는 '
                    '으로서 로서 별 마다 처럼 보다 들 에는 에도 으로는 로는 과의 와의 에서의 에서는 이란 란 이랑 랑 하고 '
                    '이고요 입니다 이에요 예요'.split(), key=len, reverse=True)
_BAD_END = tuple('다 고 며 서 게 지 면 해 한 할 된 될 하는 있는 없는 했다 한다 된다 니다 습니다 거나 려면 도록 으며 지만 '
                 '아 어 야 요 죠 네 았 었 였 는 던 데 니 까 자 냐 하 하기'.split())
_STOP = set('''그리고 그러나 하지만 또는 다만 이후 이전 경우 위해 통해 대한 대해 따라 관련 기준 내용 사항 정도 이상 이하 이내
각각 해당 모든 일부 현재 아직 같은 다른 이번 하나 우리 저희 여부 확인 사용 제시 계획 방안 수행 포함 대응 구분 필요 가능 진행
제공 결과 문서 자료 근거 원문 또한 이를 이에 그것 무엇 어떻게 왜냐하면 때문 그래서 따라서 즉 예를 들어 질문 답변 말씀
제안서 제안요청서 제안 요청 사업 시스템 서비스 데이터 프로젝트 업무 관리 운영 구축 개발 지원 기능 방법 방식 부분 전체
담당 활용 적용 구성 기반 대상 단계 수준 범위 항목 요구 요구사항 내역 기간 일정 예정 목표 효과 개선 강화 추진 마련'''.split())
_PHRASE_BAD_FIRST = tuple('은 는 을 를 의 에 로 와 과 도 만 것'.split())   # 앞 어절이 조사 · 관형형으로 끝나면 구가 아니다
_ID_RE = re.compile(r'(?<![A-Za-z0-9-])[A-Z]{2,8}(?:-[A-Z0-9]{1,8})*-\d{1,5}(?![A-Za-z0-9])')
_LATIN_RE = re.compile(r'(?<![A-Za-z0-9])[A-Za-z][A-Za-z0-9]*(?:[-.&+][A-Za-z0-9]+)*')
_UNITS = sorted(['개월', '영업일', '시간', '인치', '퍼센트', '억원', '만원', '천원', '원', '억', '량', '개소', '개', '건', '명',
                 '초', '분', '일', '년', '회', '차', '대', '점', '배', '종', '곳', '%', 'ms', 'MB', 'GB', 'TB', 'km', 'kg'],
                key=len, reverse=True)
_NUM_RE = re.compile(r'(?<![\d.,A-Za-z])(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)\s?(' + '|'.join(map(re.escape, _UNITS))
                     + r')(?![A-Za-z])')


def strip_particle(word: str) -> str:
    # 조사가 두 개 겹친 경우(테스트로만, 위원에게도)까지 벗긴다.
    for _ in range(2):
        stem = _split_particle(word)[0]
        if stem == word:
            break
        word = stem
    return word


def _split_particle(word: str) -> tuple[str, str]:
    for particle in _PARTICLES:
        if word.endswith(particle) and len(word) - len(particle) >= 2:
            return word[:-len(particle)], particle
    return word, ''


def _noun_like(word: str) -> bool:
    return word not in _STOP and not word.endswith(_BAD_END)


def extract_terms(texts: Iterable[str], *, limit: int = MAX_AUTO_TERMS) -> tuple[list[dict], list[str]]:
    """(용어 [{term, kind, freq, score}] 점수 순, 교정 가드용 한글 어휘 빈도 순). 결정적이며 외부 호출이 없다."""
    text = unicodedata.normalize('NFKC', '\n'.join(t for t in texts if t))
    text = re.sub(r'https?://\S+|[\w.+-]+@[\w-]+\.[\w.]+', ' ', text)
    found: dict[str, tuple[str, int]] = {}

    ids = Counter(_ID_RE.findall(text))
    for term, freq in ids.items():
        found[term] = ('id', freq)
    latin = Counter(match for match in _LATIN_RE.findall(text)
                    if match not in ids and len(match) >= 2 and re.search(r'[A-Z0-9]', match)
                    and not re.fullmatch(r'[A-Za-z]\d+(?:\.\d+)*|[IVX]+|\d+', match)
                    and not any(match in key for key in ids))
    for term, freq in latin.items():
        found.setdefault(term, ('acronym', freq))
    numbers = Counter(f'{m.group(1)}{m.group(2)}' for m in _NUM_RE.finditer(text)
                      if not re.match(r'0\d', m.group(1)))   # 04종 · 08배 같은 날짜 · 번호 조각은 뺀다
    for term, freq in numbers.items():
        found.setdefault(term, ('number', freq))

    hangul = re.findall(r'[가-힣]+', text)
    stems = [strip_particle(word) for word in hangul]
    nouns = Counter(word for word in stems if 3 <= len(word) <= 10 and _noun_like(word))
    for term, freq in nouns.items():
        if freq >= 2:
            found.setdefault(term, ('noun', freq))
    tokens = re.findall(r'\S+', text)
    phrases = Counter()
    for first, second in zip(tokens, tokens[1:]):
        if not (re.fullmatch(r'[가-힣]{2,6}', first) and re.fullmatch(r'[가-힣]{2,10}', second)):
            continue
        second = strip_particle(second)
        if (len(second) >= 2 and _noun_like(first) and _noun_like(second) and _split_particle(first)[1] == ''
                and not first.endswith(_PHRASE_BAD_FIRST)):
            phrases[f'{first} {second}'] += 1
    for term, freq in phrases.items():
        if freq >= 2:
            found.setdefault(term, ('phrase', freq))

    def weight(term: str, kind: str) -> float:
        # 첫 글자만 대문자인 영어 낱말(Lead, Frontend)은 약어보다 낮게 친다.
        return 1.0 if kind == 'acronym' and re.fullmatch(r'[A-Z][a-z]+', term) else KIND_WEIGHT[kind]

    ranked = sorted(found.items(), key=lambda item: (-item[1][1] * weight(item[0], item[1][0]), -len(item[0]), item[0]))
    terms, per_kind = [], Counter()
    for term, (kind, freq) in ranked:
        if per_kind[kind] >= KIND_CAP.get(kind, limit):
            continue
        per_kind[kind] += 1
        terms.append({'term': term, 'kind': kind, 'freq': freq, 'score': round(freq * weight(term, kind), 2)})
        if len(terms) >= limit:
            break
    vocab_counts = Counter(hangul) + Counter(stems)
    vocab = [word for word, _ in vocab_counts.most_common(MAX_VOCAB)]
    return terms, vocab


def term_kind(term: str) -> str:
    if _ID_RE.fullmatch(term):
        return 'id'
    if _NUM_RE.fullmatch(term):
        return 'number'
    if re.search(r'[A-Za-z]', term):
        return 'acronym'
    return 'phrase' if ' ' in term else 'noun'


# ---------------------------------------------------------------- Whisper 힌트

def _estimate_tokens(text: str) -> int:
    # 토크나이저가 없을 때의 보수적 추정: 한글 음절 2토큰, 그 밖의 글자 0.6토큰.
    hangul = len(re.findall(r'[가-힣]', text))
    return int(hangul * 2 + (len(text) - hangul) * 0.6) + 1


def hotword_prompt(terms: Sequence[str], *, budget: int = HOTWORD_TOKEN_BUDGET,
                   count_tokens: Callable[[str], int] | None = None) -> str:
    """점수 순 용어를 ", "로 이어 토큰 예산 안에서 자른 힌트 문자열. 숫자 용어 · 중복은 뺀다."""
    count = count_tokens or _estimate_tokens
    picked: list[str] = []
    seen: set[str] = set()
    for term in terms:
        term = (term or '').strip()
        key = _compact(term).lower()
        if not term or key in seen or term_kind(term) == 'number' or re.search(r'\d', term) and not _ID_RE.fullmatch(term):
            continue
        candidate = ', '.join([*picked, term])
        if count(candidate) > budget:
            continue
        picked.append(term)
        seen.add(key)
    return ', '.join(picked)


# ---------------------------------------------------------------- 교정

_CHO = 'ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ'
_JUNG = 'ㅏㅐㅑㅒㅓㅔㅕㅖㅗㅘㅙㅚㅛㅜㅝㅞㅟㅠㅡㅢㅣ'
_JONG = ['_'] + list('ㄱㄲㄳㄴㄵㄶㄷㄹㄺㄻㄼㄽㄾㄿㅀㅁㅂㅄㅅㅆㅇㅈㅊㅋㅌㅍㅎ')
_GROUPS = ['ㄱㄲㅋ', 'ㄷㄸㅌ', 'ㅂㅃㅍ', 'ㅅㅆ', 'ㅈㅉㅊ', 'ㄴㄹ', 'ㅇㅎ', 'ㅐㅔ', 'ㅒㅖ', 'ㅓㅗ', 'ㅚㅙㅞ', 'ㅡㅜ', 'ㅕㅛ', 'ㅢㅣ']
_SIMILAR = {(a, b) for group in _GROUPS for a in group for b in group if a != b}
FUZZY_THRESHOLD = 0.15         # 문서 어휘(vocab)로 가드할 수 있을 때
FUZZY_THRESHOLD_NO_VOCAB = 0.10

# 영문 글자 · 숫자의 한국어 읽기(약어 · ID를 한글로 받아 적은 경우)
_LETTER_READINGS = {
    'A': ('에이',), 'B': ('비',), 'C': ('씨', '시'), 'D': ('디',), 'E': ('이',), 'F': ('에프',), 'G': ('지', '쥐'),
    'H': ('에이치', '에치'), 'I': ('아이',), 'J': ('제이',), 'K': ('케이',), 'L': ('엘',), 'M': ('엠',), 'N': ('엔',),
    'O': ('오',), 'P': ('피',), 'Q': ('큐',), 'R': ('알', '아르'), 'S': ('에스',), 'T': ('티',), 'U': ('유',),
    'V': ('브이',), 'W': ('더블유',), 'X': ('엑스',), 'Y': ('와이',), 'Z': ('지', '제트', '젯'),
}
_DIGIT_READINGS = {'0': ('공', '영'), '1': ('일',), '2': ('이',), '3': ('삼',), '4': ('사',), '5': ('오',),
                   '6': ('육', '륙'), '7': ('칠',), '8': ('팔',), '9': ('구',)}
_READING_TO_LETTER = [(reading, letter) for letter, readings in _LETTER_READINGS.items() for reading in readings]
_READING_TO_DIGIT = [(reading, digit) for digit, readings in _DIGIT_READINGS.items() for reading in readings]
_SINO = {'일': 1, '이': 2, '삼': 3, '사': 4, '오': 5, '육': 6, '칠': 7, '팔': 8, '구': 9}


def _compact(text: str) -> str:
    return re.sub(r'\s+', '', text)


def _latin_key(text: str) -> str:
    return re.sub(r'[^A-Za-z0-9]', '', text).upper()


@lru_cache(maxsize=4096)
def _jamo(text: str) -> tuple:
    out = []
    for ch in text:
        offset = ord(ch) - 0xAC00
        if 0 <= offset < 11172:
            out += [('C', _CHO[offset // 588]), ('V', _JUNG[(offset % 588) // 28]), ('F', _JONG[offset % 28])]
        else:
            out.append(('X', ch))
    return tuple(out)


def jamo_cost(heard: str, term: str) -> float:
    """자모 가중 편집거리. 비슷한 자음 · 모음 치환 0.4, 받침끼리 차이 0.5, 그 밖의 치환 · 삽입 · 삭제 1."""
    a, b = _jamo(heard), _jamo(term)
    prev = [float(j) for j in range(len(b) + 1)]
    for i in range(1, len(a) + 1):
        cur = [float(i)]
        for j in range(1, len(b) + 1):
            x, y = a[i - 1], b[j - 1]
            if x == y:
                sub = 0.0
            elif x[0] != y[0]:
                sub = 1.0
            elif (x[1], y[1]) in _SIMILAR:
                sub = 0.4
            elif x[0] == 'F':
                sub = 0.5
            else:
                sub = 1.0
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + sub))
        prev = cur
    return prev[-1]


def jamo_distance(heard: str, term: str) -> float:
    """자모 가중 편집거리 ÷ 용어 자모 수."""
    return jamo_cost(heard, term) / max(1, len(_jamo(term)))


def _max_cost(syllables: int) -> float:
    # 짧은 용어일수록 엄격하게: 3음절은 비슷한 자모 하나(0.4) · 받침 하나(0.5)까지만, 자모 하나가 통째로 다르면 안 바꾼다.
    return 0.5 if syllables <= 3 else 1.0 if syllables <= 5 else 1.5


def _decode_spelled(word: str, table: list[tuple[str, str]], limit: int = 16) -> set[str]:
    """한글 단어를 글자 읽기 표로 남김없이 풀 수 있는 모든 방법(최대 limit개). 못 풀면 빈 집합."""
    results: dict[int, set[str]] = {0: {''}}
    for i in range(len(word)):
        if i not in results:
            continue
        for reading, value in table:
            if word.startswith(reading, i):
                bucket = results.setdefault(i + len(reading), set())
                for prefix in results[i]:
                    if len(bucket) < limit:
                        bucket.add(prefix + value)
    return results.get(len(word), set())


def _sino_number(word: str) -> int | None:
    """'사' → 4, '십이' → 12, '백오' → 105 (9999까지). 숫자 읽기가 아니면 None."""
    if not word or not re.fullmatch(r'[일이삼사오육칠팔구십백천]+', word):
        return None
    total, current = 0, 0
    for ch in word:
        if ch in _SINO:
            if current:
                return None
            current = _SINO[ch]
        else:
            unit = {'십': 10, '백': 100, '천': 1000}[ch]
            total += (current or 1) * unit
            current = 0
    return total + current


def _word_keys(word: str) -> set[tuple[str, str]]:
    """한 어절이 나타낼 수 있는 (글자열, 종류) 후보. 종류 L=영문, D=숫자. 영문/숫자 어절은 그대로 쓴다."""
    if re.fullmatch(r'[A-Za-z0-9\-]+', word):
        key = _latin_key(word)
        return {(key, 'A')} if key else set()
    if not re.fullmatch(r'[가-힣]+', word):
        return set()
    keys = {(value, 'L') for value in _decode_spelled(word, _READING_TO_LETTER)}
    keys |= {(value, 'D') for value in _decode_spelled(word, _READING_TO_DIGIT)}
    number = _sino_number(word)
    if number is not None:
        keys.add((str(number), 'D'))
    return keys


@dataclass
class _Term:
    text: str
    compact: str
    kind: str
    latin_key: str = ''
    letters: str = ''
    digits: str = ''


@dataclass
class Dictionary:
    """교정 · 힌트 · 판정에 쓰는 한 제안의 용어 사전(점수 순)."""
    terms: list[str] = field(default_factory=list)
    vocab: frozenset[str] = frozenset()

    def __bool__(self) -> bool:
        return bool(self.terms)


class _Corrector:
    def __init__(self, dictionary: Dictionary):
        self.vocab = dictionary.vocab
        self.threshold = FUZZY_THRESHOLD if self.vocab else FUZZY_THRESHOLD_NO_VOCAB
        self.latin: dict[str, _Term] = {}
        self.spelled: list[_Term] = []
        self.korean: dict[str, _Term] = {}
        for raw in dictionary.terms:
            text = unicodedata.normalize('NFKC', raw or '').strip()
            if not text:
                continue
            kind = term_kind(text)
            term = _Term(text, _compact(text), kind)
            if re.search(r'[A-Za-z]', text):
                term.latin_key = _latin_key(text)
                if len(term.latin_key) >= 2:
                    self.latin.setdefault(term.latin_key, term)
                match = re.fullmatch(r'([A-Z]{2,8}(?:-[A-Z]{1,8})*)(?:-(\d{1,5}))?', text)
                if match:
                    term.letters, term.digits = _latin_key(match.group(1)), match.group(2) or ''
                    # 한글 읽기로 풀 대상: 글자 3개 이상 약어, 또는 ID(글자+숫자). 'AI' ← '아이' 같은 일반어 충돌을 막는다.
                    if len(term.letters) >= 3 or term.digits:
                        self.spelled.append(term)
            elif re.fullmatch(r'[가-힣 ]+', text) and len(term.compact) >= 3:
                self.korean.setdefault(term.compact, term)
        self.known = set(self.korean)
        # 자모 거리 교정은 한 단어 용어에만 쓴다. 2어절 구(품질 감사)는 띄어쓰기 변형만 맞춘다:
        # 실녹음에서 '품질검사'(다른 실제 단어)를 '품질 감사'로 바꾼 오교정이 있었다.
        self.fuzzy_targets = {compact: term for compact, term in self.korean.items() if ' ' not in term.text}

    # 창 하나(어절 목록)를 용어로 바꿀 수 있으면 (용어, 종류, 거리) 반환
    def _latin_match(self, core: list[str]) -> tuple[_Term, str, float] | None:
        if not all(re.fullmatch(r'[A-Za-z0-9\-.&+]+', w) for w in core) or not any(re.search(r'[A-Za-z]', w) for w in core):
            return None
        term = self.latin.get(_latin_key(''.join(core)))
        if term is None or ' '.join(core) == term.text:
            return None
        return term, 'latin', 0.0

    def _spelled_match(self, core: list[str]) -> tuple[_Term, str, float] | None:
        if not self.spelled or not any(re.search(r'[가-힣]', w) for w in core):
            return None
        hangul = sum(len(re.findall(r'[가-힣]', w)) for w in core)
        if hangul < 3:
            return None
        options: set[tuple[str, str]] = {('', '')}
        for word in core:
            keys = _word_keys(word)
            if not keys:
                return None
            options = {(text + value, kinds + kind) for text, kinds in options for value, kind in keys}
            if len(options) > 512:
                return None
        for term in self.spelled:
            for text, kinds in options:
                if self._spells(term, text, kinds):
                    return term, 'spelled', 0.0
        return None

    @staticmethod
    def _spells(term: _Term, text: str, kinds: str) -> bool:
        # 글자 부분(L/A)이 약어 글자와 정확히 같고, 숫자 부분(D/A)은 값이 같아야 한다(004 = 공공사 = 사).
        letters = ''.join(ch for ch in text if ch.isalpha())
        digits = ''.join(ch for ch in text if ch.isdigit())
        if letters != term.letters:
            return False
        if not term.digits:
            return not digits
        return bool(digits) and int(digits) == int(term.digits) and text == letters + digits

    def _spacing_match(self, core: list[str]) -> tuple[_Term, str, float] | None:
        if len(core) < 2 or not all(re.fullmatch(r'[가-힣]+', w) for w in core):
            return None
        term = self.korean.get(''.join(core))
        if term is None or ' '.join(core) == term.text:
            return None
        return term, 'spacing', 0.0

    def _fuzzy_match(self, core: list[str]) -> tuple[_Term, str, float] | None:
        if not all(re.fullmatch(r'[가-힣]+', w) for w in core):
            return None
        joined = ''.join(core)
        if len(joined) < 3 or joined in self.known or joined in self.vocab or joined.endswith(_BAD_END):
            return None
        # 여러 어절 창: 앞 어절에 조사 · 어미가 붙어 있거나, 모든 어절이 문서 어휘이면 이미 맞는 말이다.
        if len(core) > 1 and (any(_split_particle(w)[1] or w.endswith(_BAD_END) for w in core[:-1])
                              or all(w in self.vocab or strip_particle(w) in self.vocab for w in core)):
            return None
        best = None
        for compact, term in self.fuzzy_targets.items():
            if abs(len(compact) - len(joined)) > 1:
                continue
            cost = jamo_cost(joined, compact)
            distance = cost / max(1, len(_jamo(compact)))
            if (cost <= _max_cost(len(compact)) and distance <= self.threshold
                    and (best is None or distance < best[2])):
                best = (term, 'fuzzy', round(distance, 3))
        return best

    def correct(self, text: str) -> tuple[str, list[dict]]:
        words = text.split()
        out, corrections, i = [], [], 0
        while i < len(words):
            replaced = None
            for n in (6, 5, 4, 3, 2, 1):
                if i + n > len(words):
                    continue
                window = words[i:i + n]
                lead = re.match(r'^[(\["\'“‘]*', window[0]).group(0)
                trail = re.search(r'[)\]"\'”’,.?!:;…]*$', window[-1]).group(0)
                core = list(window)
                core[0] = core[0][len(lead):]
                core[-1] = core[-1][:len(core[-1]) - len(trail)] if trail else core[-1]
                if not all(core) or any(re.search(r'[,.?!;:]$', w) for w in window[:-1]):
                    continue
                last, particle = _split_particle(core[-1]) if re.search(r'[가-힣]$', core[-1]) else (core[-1], '')
                candidates = [(core, '', True)]
                if particle:
                    candidates.insert(0, (core[:-1] + [last], particle, True))
                else:
                    # 'DB는' · '사를'처럼 앞이 한 글자인 어절: 약어 · ID 맞춤에서만 조사를 뗀다(한국어 교정에는 쓰지 않음).
                    loose = re.fullmatch(r'(.+?)(을|를|은|는|이|가|에|로|의|도|와|과)', core[-1])
                    if loose:
                        candidates.insert(0, (core[:-1] + [loose.group(1)], loose.group(2), False))
                for body, tail, korean in candidates:
                    # 5~6어절 창은 한 글자씩 끊어 읽은 약어 · ID(에스 이 알 공 공 사)만 본다.
                    if n > 4 or not korean:
                        match = self._spelled_match(body) or (self._latin_match(body) if n <= 4 else None)
                    else:
                        match = (self._latin_match(body) or self._spelled_match(body) or self._spacing_match(body)
                                 or (self._fuzzy_match(body) if n <= 3 else None))
                    if match:
                        replaced = (n, lead, trail, body, tail, match)
                        break
                if replaced:
                    break
            if replaced is None:
                out.append(words[i])
                i += 1
                continue
            n, lead, trail, body, tail, (term, kind, distance) = replaced
            out.append(f'{lead}{term.text}{tail}{trail}')
            entry = {'from': ' '.join(body) + tail, 'to': term.text + tail, 'kind': kind}
            if kind == 'fuzzy':
                entry['distance'] = distance
            corrections.append(entry)
            i += n
        return ' '.join(out), corrections


def correct_transcript(text: str, dictionary: Dictionary | Sequence[str] | None) -> tuple[str, list[dict]]:
    """(교정된 전사, 적용한 교정 [{from, to, kind, distance?}]). 사전이 비었거나 바꿀 곳이 없으면 원문 그대로."""
    if isinstance(dictionary, (list, tuple)):
        dictionary = Dictionary(list(dictionary))
    if not text or not dictionary:
        return text, []
    corrected, corrections = _Corrector(dictionary).correct(text)
    return (corrected, corrections) if corrections else (text, [])


def judge_terms(dictionary: Dictionary | None) -> list[str]:
    """판정 프롬프트에 넣을 용어(개수 · 글자 수 상한)."""
    picked, size = [], 0
    for term in (dictionary.terms if dictionary else []):
        if len(picked) >= JUDGE_TERM_LIMIT or size + len(term) > JUDGE_TERM_CHARS:
            break
        picked.append(term)
        size += len(term) + 2
    return picked


# ---------------------------------------------------------------- 저장

def _db() -> sqlite3.Connection:
    db = lab_store._connect()
    db.execute('''CREATE TABLE IF NOT EXISTS lab_term_dictionary (
        id TEXT PRIMARY KEY, project_id TEXT NOT NULL, term TEXT NOT NULL, kind TEXT NOT NULL,
        source TEXT NOT NULL CHECK (source IN ('auto','user')), freq INTEGER NOT NULL DEFAULT 0,
        score REAL NOT NULL DEFAULT 0, hidden INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, UNIQUE(project_id, term))''')
    db.execute('CREATE INDEX IF NOT EXISTS lab_term_dictionary_project ON lab_term_dictionary(project_id, hidden, score)')
    db.execute('''CREATE TABLE IF NOT EXISTS lab_term_vocab (
        project_id TEXT PRIMARY KEY, vocab_json TEXT NOT NULL, built_at TEXT NOT NULL)''')
    return db


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _public(row) -> dict:
    return {'id': row['id'], 'term': row['term'], 'kind': row['kind'], 'source': row['source'], 'freq': row['freq']}


def save_auto_terms(project_id: str, terms: list[dict], vocab: list[str]) -> int:
    """자동 용어를 새로 바꾼다. 사용자가 추가한 용어와 지운(hidden) 자동 용어는 그대로 둔다."""
    with _db() as db:
        db.execute("DELETE FROM lab_term_dictionary WHERE project_id=? AND source='auto' AND hidden=0", (project_id,))
        kept = {row['term'] for row in db.execute('SELECT term FROM lab_term_dictionary WHERE project_id=?', (project_id,))}
        rows = [(uuid.uuid4().hex[:16], project_id, item['term'], item['kind'], int(item['freq']), float(item['score']))
                for item in terms[:MAX_AUTO_TERMS] if item['term'] not in kept]
        db.executemany("INSERT OR IGNORE INTO lab_term_dictionary(id,project_id,term,kind,source,freq,score) "
                       "VALUES(?,?,?,?,'auto',?,?)", rows)
        db.execute('INSERT OR REPLACE INTO lab_term_vocab(project_id,vocab_json,built_at) VALUES(?,?,?)',
                   (project_id, json.dumps(vocab[:MAX_VOCAB], ensure_ascii=False), _now()))
    return len(rows)


def build_from_texts(project_id: str, texts: Iterable[str]) -> int:
    terms, vocab = extract_terms(texts)
    return save_auto_terms(project_id, terms, vocab)


def _project_texts(project_id: str) -> list[str]:
    from .documents import extract_units  # lazy: 문서 파서는 무겁다
    texts = []
    for item in lab_store.list_project_files(project_id):
        if item['kind'] not in ('RFP', 'PROPOSAL', 'EXPECTED_QA'):
            continue
        try:
            units, _ = extract_units(item['stored_path'])
        except Exception:
            logger.warning('term dictionary: could not read %s for proposal %s', item['stored_path'], project_id,
                           exc_info=True)
            continue
        texts.extend(unit.text for unit in units)
    return texts


def ensure_built(project_id: str) -> None:
    """이 변경 전에 분석된 제안: 처음 쓸 때 올린 문서로 사전을 만든다(한 번만; 실패해도 예외를 내지 않음)."""
    try:
        with _db() as db:
            if db.execute('SELECT 1 FROM lab_term_vocab WHERE project_id=?', (project_id,)).fetchone():
                return
        build_from_texts(project_id, _project_texts(project_id))
    except Exception:
        logger.exception('term dictionary lazy build failed for proposal %s', project_id)


def list_terms(project_id: str) -> list[dict]:
    ensure_built(project_id)
    with _db() as db:
        rows = db.execute("SELECT * FROM lab_term_dictionary WHERE project_id=? AND hidden=0 "
                          "ORDER BY CASE source WHEN 'user' THEN 0 ELSE 1 END, score DESC, created_at, term",
                          (project_id,)).fetchall()
    return [_public(row) for row in rows]


def clean_term(raw: str) -> str:
    term = re.sub(r'\s+', ' ', unicodedata.normalize('NFKC', raw or '')).strip()
    if not term:
        raise ValueError('용어를 입력해 주세요.')
    if len(term) > TERM_MAX_LEN:
        raise ValueError(f'용어는 {TERM_MAX_LEN}자까지 입력할 수 있습니다.')
    if any(unicodedata.category(ch).startswith('C') for ch in term):
        raise ValueError('용어에 쓸 수 없는 문자가 있습니다.')
    return term


def add_term(project_id: str, raw: str) -> dict:
    term = clean_term(raw)
    ensure_built(project_id)
    with _db() as db:
        row = db.execute('SELECT * FROM lab_term_dictionary WHERE project_id=? AND term=?', (project_id, term)).fetchone()
        if row is not None:
            if row['hidden']:   # 지웠던 자동 용어를 다시 넣으면 사용자 용어로 되살린다
                db.execute("UPDATE lab_term_dictionary SET hidden=0, source='user' WHERE id=?", (row['id'],))
                row = db.execute('SELECT * FROM lab_term_dictionary WHERE id=?', (row['id'],)).fetchone()
            return _public(row)
        count = db.execute('SELECT COUNT(*) FROM lab_term_dictionary WHERE project_id=? AND hidden=0',
                           (project_id,)).fetchone()[0]
        if count >= MAX_TOTAL_TERMS:
            raise ValueError(f'용어는 제안당 {MAX_TOTAL_TERMS}개까지 둘 수 있습니다. 쓰지 않는 용어를 지운 뒤 추가해 주세요.')
        term_id = uuid.uuid4().hex[:16]
        # 사용자 용어는 힌트 · 판정에서 자동 용어보다 앞에 오도록 점수를 높게 둔다.
        db.execute("INSERT INTO lab_term_dictionary(id,project_id,term,kind,source,freq,score) VALUES(?,?,?,?,'user',0,1000)",
                   (term_id, project_id, term, term_kind(term)))
        return _public(db.execute('SELECT * FROM lab_term_dictionary WHERE id=?', (term_id,)).fetchone())


def delete_term(project_id: str, term_id: str) -> bool:
    with _db() as db:
        row = db.execute('SELECT source FROM lab_term_dictionary WHERE id=? AND project_id=? AND hidden=0',
                         (term_id, project_id)).fetchone()
        if row is None:
            return False
        if row['source'] == 'auto':   # 재분석 때 되살아나지 않게 표시만 한다
            db.execute('UPDATE lab_term_dictionary SET hidden=1 WHERE id=?', (term_id,))
        else:
            db.execute('DELETE FROM lab_term_dictionary WHERE id=?', (term_id,))
    return True


def load_dictionary(project_id: str | None) -> Dictionary:
    """STT 힌트 · 교정 · 판정용 사전(사용자 용어 먼저, 그다음 점수 순). 실패하면 빈 사전."""
    if not project_id:
        return Dictionary()
    try:
        ensure_built(project_id)
        with _db() as db:
            rows = db.execute("SELECT term FROM lab_term_dictionary WHERE project_id=? AND hidden=0 "
                              "ORDER BY score DESC, created_at, term", (project_id,)).fetchall()
            vocab_row = db.execute('SELECT vocab_json FROM lab_term_vocab WHERE project_id=?', (project_id,)).fetchone()
        vocab = frozenset(json.loads(vocab_row['vocab_json'])) if vocab_row else frozenset()
        return Dictionary([row['term'] for row in rows], vocab)
    except Exception:
        logger.exception('could not load the term dictionary for proposal %s', project_id)
        return Dictionary()
