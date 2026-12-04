# Flyway 마이그레이션

`schema.sql`이 기준 스키마다. 기존 dev DB가 기준 스키마와 일치하면 버전 0으로 baseline을 등록한다.
Flyway가 적용하는 변경은 `V001__repair_initial_persona_project_status.sql`부터 이 경로에 둔다.

## 활성 제안 이름 중복 점검

V014 배포 전에 주 DB에서 [활성 제안 이름 중복 점검](../maintenance/check-active-project-title-duplicates.sql)을 읽기 전용으로 실행한다. 결과가 있으면 제안 ID를 기준으로 소유자와 제목 변경을 확인한 뒤 다시 점검한다. 마이그레이션의 유니크 인덱스 생성이 최종 중복 여부를 검사한다.

dev에서는 `V013`과 `V013_291`을 순서대로 적용한 뒤 `V014`를 적용한다. Flyway를 사용하지 않는 환경에서는 새 BE 배포 전에 V014의 SQL을 적용한다.

## V019 제안서 복수 등록

구버전 BE의 파일 예약 SQL은 교체 전 인덱스를 참조한다. 복수 제안서를 지원하는 AI를 먼저 배포하고, 업로드 요청을 비운 뒤 V019를 적용한다. 새 BE만 업로드 요청을 받도록 전환한 뒤 FE를 배포한다. V019는 활성 파일 인덱스만 교체한다. 기존 파일과 문서 작업 스냅샷은 보존하며, 5개 상한은 새 내용을 예약할 때 적용한다.

## 기존 회차 질문 연결

V009 적용 후 [회차 질문 백필](../maintenance/backfill-session-question-ids.sql)을 주 DB에서 별도 실행한다.
한 번에 최대 1,000행을 갱신한다. 각 실행을 커밋하고 `UPDATE 0`이 나올 때까지 반복한다.

```bash
psql -X --dbname="${PTSSAM_PRIMARY_DB:?주 DB 접속 정보가 필요합니다}" -v ON_ERROR_STOP=1 \
  -f services/backend-api/src/main/resources/db/maintenance/backfill-session-question-ids.sql
```

`UPDATE 0`이어도 잠긴 질문을 건너뛰었을 수 있다. 구버전 BE 쓰기와 다른 백필 실행이 끝나면 주 DB에서 남은 대상을 확인한다.

```sql
SELECT EXISTS (
    SELECT 1
    FROM questions q
    JOIN session_personas sp ON sp.persona_id = q.persona_id
                            AND sp.session_id::text = q.metadata->>'sessionId'
    WHERE q.session_id IS NULL
) AS has_remaining;
```

결과가 `t`이면 잠금이 풀린 뒤 백필을 다시 실행한다. `f`이면 백필을 종료한다.

백필 전에도 `prepared_questions`가 회차 표식을 읽어 시작 질문에서 제외한다.
