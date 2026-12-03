"""Read explicit question blocks from uploaded text or Markdown."""
import re

EXPECTED_QA_FORMAT_INVALID = 'EXPECTED_QA_FORMAT_INVALID'
FORMAT_HELP = '예상 Q&A 문항을 찾지 못했습니다. Q1. 질문 / A: 답변 또는 질의 1. 질문 다음 줄에 답변을 적어 주세요.'

_QUESTION = r'(?:예상\s*(?:질문|질의)|질문|질의|문항|Question|Q)'
_ANSWER = r'(?:예상\s*답변|모범\s*답변|답변|응답|답|Answer|A)'


def _label(name: str) -> re.Pattern:
    return re.compile(r'(?:\*\*)?(?P<bracket>\[)?' + name + r'\s*(?P<number>\d*)(?:\*\*)?'
                      r'(?(bracket)\]\s*[.：:\-]?|\s*[.：:)\-])\s*(?:\*\*)?\s*(?P<body>.*)', re.I)


_QUESTION_LABEL = _label(_QUESTION)
_ANSWER_LABEL = _label(_ANSWER)
_INLINE_ANSWER = re.compile(r'(?<=[?？])\s+' + _ANSWER + r'\s*[:：]\s*', re.I)
_LIST = re.compile(r'^(?:[-*+]\s+|(?P<number>\d+)[.)]\s+)')
_TAG = re.compile(r'^\[[^\]]+\]\s*(?=\S)')
_PAGE = re.compile(r'\[p\.\d+\]')


def parse_qas(text: str) -> list[tuple[str, str | None]]:
    pairs = []
    question = number = None
    answer = []
    explicit_answer = False

    def finish():
        if question:
            pairs.append((question, '\n'.join(answer).strip() or None))

    for raw in text.lstrip('\ufeff').splitlines():
        line = raw.strip()
        if _PAGE.fullmatch(line):
            continue
        heading = re.match(r'^(?:#{1,6}\s*)+', line)
        content = line[heading.end():] if heading else line
        marker = _LIST.match(content)
        label = content[marker.end():] if marker else content
        q = _QUESTION_LABEL.fullmatch(label)
        a = _ANSWER_LABEL.fullmatch(label)
        list_number = marker['number'] if marker else None
        numbered_question = list_number and not a and label.endswith(('?', '？'))
        if q or numbered_question:
            finish()
            question = _TAG.sub('', q['body']) if q else label
            number = (q['number'] if q else None) or list_number
            parts = _INLINE_ANSWER.split(question, maxsplit=1)
            question = parts[0]
            explicit_answer = len(parts) == 2
            answer = parts[1:]
        elif a:
            answer_number = a['number'] or list_number
            if not question or explicit_answer or (answer_number and answer_number != number):
                finish()
                question = None
            explicit_answer = True
            if question and a['body']:
                answer.append(a['body'])
        elif heading or re.fullmatch(r'-{3,}', line):
            finish()
            question = None
        elif question:
            answer.append(raw.rstrip())
        elif question == '' and line:
            # A label on its own line introduces the next line of question text.
            question = line
    finish()
    return pairs
