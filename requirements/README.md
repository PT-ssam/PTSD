# 기능·비기능 원장 관리

기능 121개와 비기능 조건 16개를 `registry.json`으로 관리합니다. 기존 FR/NFR ID는 유지하며, 최신 검토 내역은 `reviews/2026-12-01.md`에 기록했습니다.
팀원은 기존 방식대로 개발·커밋·PR을 진행합니다. 커밋 메시지나 제품 코드에 요구사항 번호를 적을 필요가 없습니다.

## 업무 분류

| FR 업무 코드 | 업무 단위 | 경계 |
|---|---|---|
| 01 | 계정·인증 | 회원가입, 인증, 내 정보, 관리자 계정 관리 |
| 02 | 제안 관리 | 제안 기본 정보, 휴지통·복구, 제안 준비 일정 |
| 03 | 제안 자료 관리·분석 | 업로드, 파싱, 임베딩, RFP·제안서 분석, 근거·용어 |
| 04 | 심사위원 관리 | 위원 설정·구성·공유·구성 이력 |
| 05 | 질의응답 연습 | 질문 생성, 회차, 음성, 답변, 꼬리질문·끼어들기 |
| 06 | 연습 결과·피드백 | 평가, 보고서, 누적 분석, 복기·북마크 |
| 07 | 현장 심사 경험 관리·활용 | 현장 질문·배경 축적과 질문 방식 반영 |

NFR 품질 분류는 01 성능, 02 보안·개인정보, 03 신뢰성·복구, 04 사용성·접근성, 05 운영·유지보수, 06 호환성·환경입니다.
운영자 로그·벤치마크 같은 도구를 7개 제품 업무에 억지로 넣지 않습니다. 규칙이 없거나 여러 업무에 걸치면 미분류 후보로 남깁니다.

## ID·이름 규칙

- `FR-abcd`, `NFR-abcd`: ab는 업무/품질 분류, cd는 분류 안의 순번 01~99입니다.
- 명칭은 ‘대상 + 동작’으로 작성합니다. 예: 제안 등록, 심사위원 구성 조회.
- 한 사용자 기능에 여러 API·화면·처리 모듈이 있어도 하나의 ID를 유지합니다.
- 기존 ID·내부 키·발급 분류는 고정합니다. 이름·설명·근거·구현 상태를 수정할 수 있습니다.
- 기능 삭제는 원장 행 삭제 대신 `retire` 처리합니다. 번호를 재사용하지 않습니다.
- 업무 재분류가 반드시 필요하면 기존 항목을 폐기하고 새 항목에 이전 ID를 기록하는 별도 검토를 진행합니다. 자동으로 번호를 바꾸지 않습니다.
- 분류별 99개를 넘으면 발급을 중단합니다. 다른 업무 번호를 임의로 빌리지 않습니다.
- `status`는 원장 active/retired 상태입니다. 실제 구현 상태는 `implementation`으로 구분합니다.
- `evidence`는 코드 파일·함수/경로 연결입니다. 파일 변경은 관련 기능의 변경 후보이며, 기능 의미가 바뀌었다는 확정은 아닙니다.

## 자동으로 하는 일

`Feature inventory review`는 develop 반영 또는 develop 대상 PR에서 실행합니다.

1. ID 중복·형식·카운터 및 이전 원장과의 ID 불변 규칙을 검사합니다.
2. 마지막 검토 커밋부터 변경된 서비스 파일을 비교합니다.
3. 기존 원장에 연결된 항목과 새 API·JS export·Vue route 후보를 모읍니다.
4. `classification_rules.json`의 우선순위 규칙으로 업무 분류를 제안합니다.
5. Actions 실행 Summary와 다운로드 산출물에 `REVIEW.md`, `review.json`, FR/NFR CSV를 남깁니다.

이 작업은 읽기 권한만 사용하고 별도 AI API를 호출하지 않습니다. 제품 코드를 import하거나 서버·DB를 실행하지 않습니다.
새 API가 새 업무 기능인지, 기존 함수를 고친 것이 새 기능인지, 한국어 명칭이 적절한지는 검토자가 판단합니다.
함수 본문 안의 의미 변화, 런타임 조립 라우터, API prefix의 복잡한 결합을 완전하게 해석하지 않습니다.
정적 분석을 못 한 파일·동적 매핑은 보고서의 확인 사항 또는 파일 변경 내역으로 확인합니다.

## PM의 최소 작업

1. GitHub Actions에서 `Feature inventory review` 결과를 엽니다.
2. 신규 후보를 확인하고 필요한 항목의 분류·명칭을 정합니다. 기존 기능 내부 수정이라면 신규 번호를 발급하지 않습니다.
3. 아래 형식의 결정 JSON을 준비합니다.
4. Actions → `Register reviewed requirements` → Run workflow에서 **develop**을 선택합니다.
5. `expected_sha`에 보고서 target 커밋을 넣고 `decisions_json`에 결정 배열을 입력합니다.
6. 보고서 전체 변경을 확인했을 때만 `checkpoint`를 체크합니다. 일부만 검토하면 체크하지 않습니다.
7. 자동 생성된 `automation/feature-registry` 브랜치의 변경을 확인하고 PR을 병합합니다.

원장 발급 작업은 한 번에 하나만 실행합니다. 미병합 발급 브랜치가 있으면 다음 발급을 중단하므로, 먼저 기존 PR을 병합하거나 폐기합니다.
기존 발급 PR을 squash/rebase 병합했다면 원래 브랜치 커밋이 develop의 조상이 아니므로 브랜치를 삭제한 뒤 다시 실행합니다.
실행 중 develop이 바뀌면 오래된 검토 결과로 발급하지 않고 중단합니다.
저장소에서 Actions의 PR 생성이 금지되어 있으면 번호 발급 브랜치는 남고 비교 링크가 Summary에 표시됩니다. 그 링크에서 PR을 생성합니다.

### 새 기능 추가

`key`는 보고서의 후보 키를 복사합니다. ID는 쓰지 않습니다. 아래 배열은 형식 예시이며 실제 신규 요구사항이 아닙니다.

```json
[
  {
    "action": "add",
    "key": "code.보고서의후보키",
    "kind": "FR",
    "group": "05",
    "name": "검토한 기능명",
    "description": "검토한 기능의 범위와 동작을 적습니다.",
    "implementation": "PoC 코드",
    "evidence": [{"path": "services/실제파일.py", "symbol": "POST /실제경로"}],
    "notes": "필요한 확인 사항"
  }
]
```

### 기존 항목 수정·폐기·후보 제외

```json
[
  {"action": "update", "id": "FR-0101", "notes": "동일 기능의 내부 구현 변경을 확인했습니다."},
  {"action": "dismiss", "key": "code.보고서의후보키", "reason": "기존 기능의 보조 API입니다."}
]
```

삭제된 기능은 `{"action":"retire","id":"FR-0101","notes":"폐기 사유"}` 형식을 사용합니다.
신규·폐기 없이 전체 변경을 확인했다면 `[{"action":"acknowledge","reason":"기존 기능 내부 수정만 확인했습니다."}]`를 입력하고 checkpoint를 체크합니다.
복수 결정 중 하나라도 잘못되면 파일을 저장하지 않습니다. 동일 내부 키를 다시 등록하면 중복 번호를 만들지 않고 실패합니다.
특정 후보를 dismiss한 뒤 다시 등록해야 하면 그 후보 키를 add 결정으로 등록할 수 있습니다.

`FILE_CHANGE`의 제외는 당시 파일 변경에만 적용합니다. 같은 변경을 다시 검사하거나 다른 파일만 수정하면
제외 상태가 유지되며, 같은 파일을 나중에 다시 수정하거나 되돌리면 새 후보로 표시합니다.
이를 위해 후보 키에는 파일 경로와 해당 파일의 마지막 변경 커밋을 사용합니다.
이전 버전에서 파일 경로만으로 제외했던 `FILE_CHANGE`는 수정 후 한 번 다시 표시될 수 있습니다.
기존 FR/NFR 번호와 이미 등록한 기능의 고정 내부 키는 변경하지 않습니다.

## 로컬 실행

Python 3.12와 Git만 있으면 됩니다. 별도 패키지 설치가 없습니다.

```bash
python tools/feature_registry/manage.py validate
python -m unittest discover -s tests/feature_registry -v
python tools/feature_registry/manage.py scan --out feature-review
python tools/feature_registry/manage.py apply --decisions decisions.json --checkpoint
python tools/feature_registry/manage.py export
```

`scan --base <SHA> --target <SHA>`로 범위를 지정할 수 있습니다. 기본 기준은 원장의 reviewed_commit입니다.
`apply`는 현재 Git 커밋에 근거 파일이 실제로 있는지 확인합니다. 제품 코드의 이름이나 API 주소를 바꾸지 않습니다.

## 기존 자료·드라이브

현재 기능 목록: https://docs.google.com/spreadsheets/d/1oxKRFoEuTOz4pxShh04sWeN7wTijdPFNCNv8OSGYv7g/edit

원본은 Git의 JSON 원장입니다. `generated/INVENTORY.md`, `FR.csv`, `NFR.csv`는 원장에서 생성합니다.
드라이브 시트에는 기존 ID를 유지하고 내부 키·원장 상태·발급 규칙을 추가합니다.
**드라이브 자동 동기화는 이번 Actions에 포함하지 않았습니다.** Google API 인증을 등록하지 않았으므로 Git 변경이 드라이브에 실시간 반영되지는 않습니다.
필요할 때 CSV를 가져오거나 원장 기준으로 드라이브 갱신을 요청합니다.

## 최초 활성화와 비용

이 파일과 두 workflow가 develop에 병합되면 자동 검토를 사용할 수 있습니다. 저장소/조직이 Actions를 허용해야 합니다.
수동 workflow 목록에는 기본 브랜치에 반영된 뒤 나타납니다. 기본 브랜치가 develop인 이 저장소에서는 develop 병합 후 실행합니다.
워크플로 timeout은 5분, 산출물 보관은 7일로 제한했습니다. 실행 사용량은 저장소 소유 계정의 Actions 제공량에 포함됩니다.
AI API 비용과 Google API 인증은 필요하지 않습니다. GitHub 호스팅 실행기의 초과 사용 비용은 별개입니다.

