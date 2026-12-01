"""S3 원본 읽기 · 분석 결과 쓰기 (boto3 기본 자격증명 체인 = AWS 에서는 IAM 역할).

키 구조 (runId 없음, BE 와 합의한 고정 경로):
  projects/{projectId}/files/{fileId}/source.{ext}          BE 가 올림, AI 는 읽기만 (요청의 storageKey 를 그대로 씀)
  projects/{projectId}/files/{fileId}/parsed/assets/<이름>   AI 가 올림 (추출 이미지)
  projects/{projectId}/files/{fileId}/parsed/doc.json        AI 가 마지막에 올림 (파싱 결과)

환경변수: PTSSAM_S3_BUCKET(필수), PTSSAM_S3_REGION(없으면 AWS_REGION → AWS_DEFAULT_REGION),
PTSSAM_S3_ENDPOINT_URL(선택, MinIO · LocalStack 같은 로컬 S3 호환 서버용). 자격증명 값은 코드나 env 예시에 넣지 않는다.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, BinaryIO


_MISSING_OBJECT_CODES = {'NoSuchKey', '404', 'NotFound'}


class StorageConfigurationError(RuntimeError):
    pass


class SourceNotFoundError(RuntimeError):
    pass


class SourceAccessError(RuntimeError):
    pass


class SourceTooLargeError(RuntimeError):
    pass


def file_prefix(project_id: str, file_id: str) -> str:
    return f'projects/{project_id}/files/{file_id}/'


def parsed_key(project_id: str, file_id: str, relative: str) -> str:
    """doc.json 안의 상대경로(assets/a.png, doc.json)를 S3 절대 키로 바꾼다."""
    return f'{file_prefix(project_id, file_id)}parsed/{relative}'


def configured_bucket() -> str:
    return os.environ.get('PTSSAM_S3_BUCKET', '').strip()


def configured_region() -> str | None:
    for name in ('PTSSAM_S3_REGION', 'AWS_REGION', 'AWS_DEFAULT_REGION'):
        value = os.environ.get(name, '').strip()
        if value:
            return value
    return None


class S3Storage:
    def __init__(self, *, bucket: str | None = None, client: Any = None):
        self.bucket = bucket or configured_bucket()
        if not self.bucket:
            raise StorageConfigurationError('PTSSAM_S3_BUCKET 이 설정되지 않았습니다.')
        if client is None:
            import boto3
            endpoint = os.environ.get('PTSSAM_S3_ENDPOINT_URL', '').strip() or None
            client = boto3.client('s3', region_name=configured_region(), endpoint_url=endpoint)
        self._client = client

    @staticmethod
    def _code(exc: Exception) -> str:
        return str(getattr(exc, 'response', {}).get('Error', {}).get('Code', ''))

    def download(self, key: str, target: Path, *, max_bytes: int) -> int:
        """원본을 target 에 내려받고 바이트 수를 돌려준다. 없으면 SourceNotFoundError."""
        from botocore.exceptions import ClientError
        try:
            response = self._client.get_object(Bucket=self.bucket, Key=key)
        except ClientError as exc:
            code = self._code(exc)
            if code in _MISSING_OBJECT_CODES:
                raise SourceNotFoundError(key) from exc
            if code in {'AccessDenied', '403', 'Forbidden'}:
                raise SourceAccessError(key) from exc
            raise
        size = int(response.get('ContentLength') or 0)
        if size > max_bytes:
            response['Body'].close()
            raise SourceTooLargeError(key)
        written = 0
        with target.open('wb') as handle:
            body: BinaryIO = response['Body']
            for block in iter(lambda: body.read(1024 * 1024), b''):
                written += len(block)
                if written > max_bytes:
                    raise SourceTooLargeError(key)
                handle.write(block)
        return written

    def put_bytes(self, key: str, data: bytes, content_type: str) -> None:
        self._client.put_object(Bucket=self.bucket, Key=key, Body=data, ContentType=content_type)

    def get_bytes(self, key: str) -> bytes | None:
        from botocore.exceptions import ClientError
        try:
            return self._client.get_object(Bucket=self.bucket, Key=key)['Body'].read()
        except ClientError as exc:
            if self._code(exc) in _MISSING_OBJECT_CODES:
                return None
            raise

    def list_objects(self, prefix: str) -> list[dict]:
        """prefix 아래 객체 [{key, last_modified(datetime), size}] (페이지를 모두 읽는다)."""
        out: list[dict] = []
        token = None
        while True:
            kwargs = {'Bucket': self.bucket, 'Prefix': prefix}
            if token:
                kwargs['ContinuationToken'] = token
            response = self._client.list_objects_v2(**kwargs)
            for item in response.get('Contents') or []:
                out.append({'key': item['Key'], 'last_modified': item.get('LastModified'), 'size': item.get('Size')})
            if not response.get('IsTruncated'):
                return out
            token = response.get('NextContinuationToken')

    def delete_key(self, key: str) -> None:
        self._client.delete_object(Bucket=self.bucket, Key=key)

    def object_exists(self, key: str) -> bool:
        """Check the final object without downloading its contents."""
        from botocore.exceptions import ClientError
        try:
            self._client.head_object(Bucket=self.bucket, Key=key)
        except ClientError as exc:
            if self._code(exc) in _MISSING_OBJECT_CODES:
                return False
            raise
        return True

    def put_if_absent(self, key: str, data: bytes, content_type: str) -> bool:
        """Publish an immutable artifact. False means another PUT already succeeded."""
        from botocore.exceptions import ClientError
        try:
            self._client.put_object(Bucket=self.bucket, Key=key, Body=data,
                                    ContentType=content_type, IfNoneMatch='*')
        except ClientError as exc:
            if self._code(exc) in {'412', 'PreconditionFailed'}:
                return False
            raise
        return True
