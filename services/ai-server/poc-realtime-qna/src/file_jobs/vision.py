"""그림 분석·표 다시 읽기에 쓰는 비전 모델 호출과 설정.

설정(환경변수)
  OPENAI_API_KEY                  없으면 그림·표 단계를 건너뛰고 파서 결과를 그대로 올린다
  FILE_VISION_MODEL               기본 gpt-6-luna
  FILE_FIGURE_ANALYSIS            on/off (기본 on)
  FILE_TABLE_VISION               on/off (기본 on)
  FILE_FIGURE_MAX                 문서당 분석할 그림 수 상한 (기본 200)
  FILE_TABLE_MAX                  문서당 다시 읽을 표 수 상한 (기본 300)
  FILE_FIGURE_INCLUDE_SCAN        스캔 쪽 전체 이미지도 분석할지 (기본 off)
  FILE_SCAN_OCR                   스캔 쪽(글자층 없는 쪽) 글자 옮기기 on/off (기본 on)
  FILE_SCAN_OCR_MAX               문서당 글자를 옮길 스캔 쪽 수 상한 (기본 300)
  FILE_SCAN_OCR_RETRY_MAX         표 칸 수가 안 맞아 한 번 더 부를 스캔 쪽 수 상한 (기본 10, 0이면 다시 부르지 않음)
  FILE_SCAN_OCR_LOW_CONF_UNREADABLE  읽지 못한 곳([?])이 이 수 이상인 스캔 쪽은 신뢰도 낮음 표시 (기본 5)
  FILE_VISION_CONCURRENCY         동시 호출 수 (기본 8)
  FILE_VISION_TIMEOUT_SECONDS     호출 하나 제한 시간 (기본 90)
  FILE_VISION_DEADLINE_SECONDS    문서 하나의 그림·표 단계 전체 제한 시간. 비우면 자동:
                                  120초 + 대상 수 × 15초 ÷ 동시 호출 수 (최대 3600초). 넘으면 남은 것은 건너뜀

로그에는 개수·시간·비용만 남기고 문서 내용·이미지는 남기지 않는다.
"""
from __future__ import annotations

import base64
import json
import os
import time

PRICES = {  # 1M 토큰당 (입력, 출력) USD — 비용 기록용
    "gpt-6-luna": (0.10, 0.50),
    "gpt-6.1-terra": (1.00, 5.00),
    "gpt-6.1-sol": (2.00, 10.00),
}


class VisionUnavailable(RuntimeError):
    """API 키가 없거나 설정이 잘못됨: 단계 전체를 건너뛴다."""


def flag(name: str, default: bool = True) -> bool:
    value = os.environ.get(name, "").strip().lower()
    if not value:
        return default
    return value in {"1", "true", "on", "yes"}


def int_env(name: str, default: int, lo: int = 1, hi: int = 100_000) -> int:
    try:
        value = int(os.environ.get(name, "").strip() or default)
    except ValueError:
        return default
    return max(lo, min(hi, value))


CONCURRENCY_DEFAULT = 8
SECONDS_PER_CALL = 15


def concurrency() -> int:
    return int_env("FILE_VISION_CONCURRENCY", CONCURRENCY_DEFAULT, 1, 32)


def deadline_seconds(n_items: int) -> int:
    """설정이 있으면 그 값, 없으면 대상 수에 맞춰 자동 (테스트: 30쪽 문서 표 78개를 동시 4개로 205초)."""
    if os.environ.get("FILE_VISION_DEADLINE_SECONDS", "").strip():
        return int_env("FILE_VISION_DEADLINE_SECONDS", 1200, 30, 86400)
    return min(3600, 120 + -(-n_items * SECONDS_PER_CALL // concurrency()))


class Deadline:
    def __init__(self, seconds: int):
        self.end = time.monotonic() + seconds

    def passed(self) -> bool:
        return time.monotonic() >= self.end


class VisionClient:
    """이미지 1장 + 지시문 → strict JSON. 실패하면 (None, usage{error})를 돌려주고 예외를 올리지 않는다."""

    def __init__(self, *, model: str | None = None, client=None):
        self.model = model or os.environ.get("FILE_VISION_MODEL", "").strip() or "gpt-6-luna"
        if client is None:
            if not os.environ.get("OPENAI_API_KEY", "").strip():
                raise VisionUnavailable("OPENAI_API_KEY is not set")
            from openai import OpenAI
            client = OpenAI(timeout=int_env("FILE_VISION_TIMEOUT_SECONDS", 90, 10, 600), max_retries=2)
        self._client = client
        self.price = PRICES.get(self.model)

    def call(self, *, system: str, text: str, image: bytes, mime: str, schema: dict, name: str,
             max_output_tokens: int = 8000, detail: str = "high"):
        b64 = base64.b64encode(image).decode("ascii")
        kw = dict(model=self.model, max_output_tokens=max_output_tokens,
                  input=[{"role": "system", "content": system},
                         {"role": "user", "content": [
                             {"type": "input_text", "text": text},
                             {"type": "input_image", "image_url": f"data:{mime};base64,{b64}", "detail": detail}]}],
                  text={"format": {"type": "json_schema", "name": name, "schema": schema, "strict": True}})
        started = time.perf_counter()
        try:
            r = self._client.responses.create(**kw)
        except Exception as exc:                       # 네트워크·속도 제한 등: 이 그림/표만 건너뜀
            return None, dict(error=type(exc).__name__, status=getattr(exc, "status_code", None))
        usage = dict(sec=round(time.perf_counter() - started, 2))
        u = getattr(r, "usage", None)
        if u is not None:
            usage.update(in_tok=u.input_tokens, out_tok=u.output_tokens)
            if self.price:
                usage["cost_usd"] = round((u.input_tokens * self.price[0] + u.output_tokens * self.price[1]) / 1e6, 6)
        if getattr(r, "status", "") == "incomplete":
            return None, dict(usage, error="incomplete")
        try:
            return json.loads(r.output_text), usage
        except (TypeError, ValueError):
            return None, dict(usage, error="invalid_json")
