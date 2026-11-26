# Flyway 마이그레이션

`schema.sql`이 기준 스키마다. 기존 dev DB가 기준 스키마와 일치하면 버전 0으로 baseline을 등록한다.
Flyway가 적용하는 변경은 `V001__repair_initial_persona_project_status.sql`부터 이 경로에 둔다.
