"""신규 파일 작업의 S3 산출물 키. BE 원본과 legacy 결과는 별도 경로를 쓴다."""
import re

from ..ai_eval.object_storage import file_prefix

_VERSION = r"[a-z0-9-]+/[0-9]{4}[.][0-9]{2}[.][0-9]{2}"
_UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
DOCUMENT_SUFFIX = "parsed/doc.json"


def _versioned_dir(project_id: str, file_id: str) -> str:
    return rf"{_VERSION}/{re.escape(file_prefix(project_id, file_id))}{_UUID}"


def artifact_key(project_id: str, file_id: str, relative: str) -> str:
    return f"{file_prefix(project_id, file_id)}file-jobs/v1/{relative}"


def document_key(project_id: str, file_id: str, source_key: str | None = None) -> str:
    if source_key and re.fullmatch(_versioned_dir(project_id, file_id) + r"/source[.][a-z0-9]+", source_key):
        return f"{source_key.rsplit('/', 1)[0]}/file-jobs/v1/{DOCUMENT_SUFFIX}"
    return artifact_key(project_id, file_id, DOCUMENT_SUFFIX)


def retry_document_key(project_id: str, file_id: str, source_key: str, job_id: str) -> str:
    prefix = document_key(project_id, file_id, source_key).removesuffix(DOCUMENT_SUFFIX)
    return f"{prefix}retries/{job_id}/{DOCUMENT_SUFFIX}"


def valid_document_key(project_id: str, file_id: str, key: str) -> bool:
    directories = rf"(?:{re.escape(file_prefix(project_id, file_id).rstrip('/'))}|{_versioned_dir(project_id, file_id)})"
    return re.fullmatch(
        directories + rf"/file-jobs/v1/(?:retries/{_UUID}/)?" + re.escape(DOCUMENT_SUFFIX), key,
    ) is not None
