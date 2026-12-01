# Flyway 마이그레이션

`schema.sql`이 기준 스키마다. 기존 dev DB가 기준 스키마와 일치하면 버전 0으로 baseline을 등록한다.
Flyway가 적용하는 변경은 `V001__repair_initial_persona_project_status.sql`부터 이 경로에 둔다.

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
