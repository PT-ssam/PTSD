"""신규 파일 작업의 S3 산출물 키. BE 원본과 legacy 결과는 별도 경로를 쓴다."""
from ..ai_eval.object_storage import file_prefix


def artifact_key(project_id: str, file_id: str, relative: str) -> str:
    return f"{file_prefix(project_id, file_id)}file-jobs/v1/{relative}"


def document_key(project_id: str, file_id: str) -> str:
    return artifact_key(project_id, file_id, "parsed/doc.json")
