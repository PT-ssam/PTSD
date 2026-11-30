"""Explicitly configured Amazon Bedrock OpenAI-compatible structured output client.

Nothing in this module loads the existing public OpenAI .env values. A caller must
provide the Bedrock endpoint and its credential through dedicated environment
variables before it can send any prompt or document content.
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import urlparse

from jsonschema import Draft202012Validator
from openai import OpenAI

Task = Literal["initial_questions", "session_updates", "judge_evaluation", "feedback_audit"]

TASK_MODEL_ENV = {
    "initial_questions": "BEDROCK_MODEL_INITIAL_QUESTIONS",
    "session_updates": "BEDROCK_MODEL_SESSION_UPDATES",
    "judge_evaluation": "BEDROCK_MODEL_JUDGE_EVALUATION",
    "feedback_audit": "BEDROCK_MODEL_FEEDBACK_AUDIT",
}

# Bedrock structured output supports a JSON Schema subset. The full schema remains
# the application contract; constraints outside the service subset are validated
# locally after generation.
_BEDROCK_UNSUPPORTED_SCHEMA_KEYS = {
    "$schema", "$id", "title", "minLength", "maxLength", "minimum", "maximum",
    "exclusiveMinimum", "exclusiveMaximum", "multipleOf", "minItems", "maxItems",
    "uniqueItems", "patternProperties", "dependentRequired", "if", "then",
    "else", "not", "contains", "minProperties", "maxProperties", "allOf",
}


class GatewayConfigurationError(RuntimeError):
    pass


class StructuredOutputError(RuntimeError):
    pass


@dataclass(frozen=True)
class StructuredModelResult:
    data: dict[str, Any]
    model_id: str
    latency_ms: int
    retry_count: int


def bedrock_schema_subset(schema: dict[str, Any]) -> dict[str, Any]:
    """Return a copy with constraints Bedrock's structured output subset lacks.

    The original full JSON Schema must still be used for local validation.
    """
    if isinstance(schema, list):
        return [bedrock_schema_subset(item) if isinstance(item, (dict, list)) else item for item in schema]
    if not isinstance(schema, dict):
        return schema
    result: dict[str, Any] = {}
    for key, value in schema.items():
        if key in _BEDROCK_UNSUPPORTED_SCHEMA_KEYS:
            continue
        if key in ("properties", "$defs", "definitions") and isinstance(value, dict):
            # Keys here are user-chosen names (a property may be called "title"), not schema keywords.
            result[key] = {name: bedrock_schema_subset(sub) for name, sub in value.items()}
        else:
            result[key] = bedrock_schema_subset(value) if isinstance(value, (dict, list)) else value
    return result


def contract_definition(contract: dict[str, Any], definition_name: str) -> dict[str, Any]:
    """Build a standalone object schema while keeping internal `$defs` resolvable."""
    definitions = contract.get("$defs")
    if not isinstance(definitions, dict) or definition_name not in definitions:
        raise ValueError(f"Unknown JSON Schema definition: {definition_name}")
    definition = definitions[definition_name]
    if not isinstance(definition, dict) or definition.get("type") != "object":
        raise ValueError(f"Definition {definition_name!r} must be an object schema")
    return {
        "$schema": contract.get("$schema", "https://json-schema.org/draft/2020-12/schema"),
        "$defs": definitions,
        **definition,
    }


def validate_bedrock_strict_shape(schema: dict[str, Any]) -> None:
    """Reject schemas that would fail Bedrock's strict JSON Schema requirements."""
    if isinstance(schema, list):
        for item in schema:
            validate_bedrock_strict_shape(item)
        return
    if not isinstance(schema, dict):
        return
    if schema.get("type") == "object":
        properties = schema.get("properties", {})
        required = set(schema.get("required", []))
        if set(properties) != required:
            raise ValueError("Bedrock strict JSON Schema requires every object property to be listed in required")
        if schema.get("additionalProperties") is not False:
            raise ValueError("Bedrock strict JSON Schema requires additionalProperties=false on every object")
    for value in schema.values():
        validate_bedrock_strict_shape(value)


class BedrockStructuredGateway:
    """Model router with explicit Bedrock endpoint, task models, and schema checks."""

    def __init__(self, *, timeout_seconds: float = 180.0, max_invalid_output_retries: int = 1) -> None:
        if timeout_seconds < 120:
            raise ValueError("timeout_seconds must be >= 120 for Bedrock's first-time schema compilation.")
        base_url = os.environ.get("BEDROCK_OPENAI_BASE_URL", "").strip()
        api_key = os.environ.get("BEDROCK_API_KEY", "").strip()
        if not base_url or not api_key:
            raise GatewayConfigurationError(
                "Set BEDROCK_OPENAI_BASE_URL and BEDROCK_API_KEY explicitly; "
                "this gateway never falls back to OPENAI_API_KEY or the public OpenAI endpoint."
            )
        parsed_url = urlparse(base_url)
        if (
            parsed_url.scheme != "https"
            or not parsed_url.hostname
            or "bedrock" not in parsed_url.hostname
            or not parsed_url.hostname.endswith((".amazonaws.com", ".api.aws"))
            or not parsed_url.path.rstrip("/").endswith("/openai/v1")
        ):
            raise GatewayConfigurationError(
                "BEDROCK_OPENAI_BASE_URL must be an HTTPS Amazon Bedrock OpenAI-compatible endpoint "
                "ending in /openai/v1."
            )
        if max_invalid_output_retries < 0:
            raise ValueError("max_invalid_output_retries must be >= 0")
        try:
            max_completion_tokens = int(os.environ.get("BEDROCK_MAX_COMPLETION_TOKENS", "8192"))
        except ValueError as error:
            raise GatewayConfigurationError("BEDROCK_MAX_COMPLETION_TOKENS must be a positive integer.") from error
        if max_completion_tokens <= 0:
            raise GatewayConfigurationError("BEDROCK_MAX_COMPLETION_TOKENS must be a positive integer.")
        self._client = OpenAI(
            base_url=base_url,
            api_key=api_key,
            timeout=timeout_seconds,
            max_retries=0,
        )
        self._models = {
            task: os.environ.get(env_name, "").strip()
            for task, env_name in TASK_MODEL_ENV.items()
        }
        self._model_env = TASK_MODEL_ENV
        self._max_invalid_output_retries = max_invalid_output_retries
        self._max_completion_tokens = max_completion_tokens

    def _reasoning_kwargs(self, task: str) -> dict[str, Any]:
        return {}

    def generate_json(
        self,
        *,
        task: Task,
        schema_name: str,
        schema: dict[str, Any],
        system_prompt: str,
        payload: dict[str, Any],
        temperature: float = 0,
        images: list[dict[str, str]] | None = None,
    ) -> StructuredModelResult:
        # `images`: optional vision input [{'mime': 'image/png', 'data': <base64>}] attached to the user message
        # (image summary step). Logged as a count only, never the bytes.
        # Every attempt (success, schema failure, refusal, exception) is recorded for the admin AI log.
        model_id = self._models.get(task, "")
        reasoning_effort = self._reasoning_kwargs(task).get("reasoning_effort")
        logged = False
        usage_totals = {"input_tokens": 0, "output_tokens": 0, "attempts": 0}

        def record(status, retry_count, attempt_started, *, response=None, content=None, error=None, messages=None,
                   params=None):
            nonlocal logged
            logged = True
            try:
                from .ai_log import record_ai_call, usage_tokens
                input_tokens, output_tokens, usage = usage_tokens(response)
                usage_totals["attempts"] += 1
                usage_totals["input_tokens"] += input_tokens or 0
                usage_totals["output_tokens"] += output_tokens or 0
                try:
                    body = json.loads(content) if content else content
                except (TypeError, ValueError):
                    body = content
                choice = response.choices[0] if response is not None and getattr(response, "choices", None) else None
                record_ai_call(
                    task=task, model=model_id or None, schema_name=schema_name, status=status,
                    latency_ms=round((time.perf_counter() - attempt_started) * 1000) if attempt_started else None,
                    error=error, retry_count=retry_count, input_tokens=input_tokens, output_tokens=output_tokens,
                    reasoning_effort=reasoning_effort, system_prompt=system_prompt,
                    request={"payload": payload, "followup_messages": (messages or [])[2:], "params": params or {},
                             **({"images": len(images)} if images else {})},
                    response=None if response is None and content is None else {
                        "content": body, "finish_reason": getattr(choice, "finish_reason", None),
                        "refusal": getattr(getattr(choice, "message", None), "refusal", None), "usage": usage,
                        "response_model": getattr(response, "model", None)})
            except Exception:
                pass  # logging must never affect the AI call

        from .tracing import span
        try:
            from .ai_log import current_log_context
            purpose = current_log_context().get("purpose")
        except Exception:
            purpose = None
        with span(str(purpose or task), run_type="llm", tags=[task, schema_name],
                  inputs={"messages": [{"role": "system", "content": system_prompt},
                                       {"role": "user", "content": json.dumps(payload, ensure_ascii=False)}]},
                  metadata={"ls_provider": "openai" if isinstance(self, OpenAIStructuredGateway) else "bedrock",
                            "ls_model_name": model_id or None, "task": task, "schema_name": schema_name,
                            "reasoning_effort": reasoning_effort}) as trace_run:
            try:
                result = self._generate_json_logged(task=task, schema_name=schema_name, schema=schema,
                                                    system_prompt=system_prompt, payload=payload,
                                                    temperature=temperature, model_id=model_id, record=record,
                                                    images=images)
            except Exception as exc:
                if not logged:
                    record("ERROR", 0, None, error=f"{type(exc).__name__}: {exc}")
                trace_run.metadata(attempts=usage_totals["attempts"])
                raise
            trace_run.metadata(attempts=usage_totals["attempts"], retry_count=result.retry_count,
                               latency_ms=result.latency_ms)
            trace_run.outputs({**result.data, "usage_metadata": {
                "input_tokens": usage_totals["input_tokens"], "output_tokens": usage_totals["output_tokens"],
                "total_tokens": usage_totals["input_tokens"] + usage_totals["output_tokens"]}})
            return result

    def _generate_json_logged(self, *, task, schema_name, schema, system_prompt, payload, temperature, model_id,
                              record, images=None) -> StructuredModelResult:
        if not model_id:
            raise GatewayConfigurationError(f"Set {self._model_env[task]} to a model ID.")
        Draft202012Validator.check_schema(schema)
        validator = Draft202012Validator(schema)
        model_schema = bedrock_schema_subset(schema)
        validate_bedrock_strict_shape(model_schema)
        user_payload = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        user_content: Any = user_payload
        if images:
            user_content = [{"type": "text", "text": user_payload}] + [
                {"type": "image_url", "image_url": {"url": f"data:{item['mime']};base64,{item['data']}"}}
                for item in images]
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ]
        started = time.perf_counter()
        max_tokens = (getattr(self, "_initial_max_completion_tokens", self._max_completion_tokens)
                      if task == "initial_questions" else self._max_completion_tokens)
        params = {"model": model_id, "max_completion_tokens": max_tokens, "schema_name": schema_name,
                  **self._reasoning_kwargs(task)}

        for retry_count in range(self._max_invalid_output_retries + 1):
            attempt_started = time.perf_counter()
            try:
                response = self._client.chat.completions.create(
                    model=model_id,
                    messages=messages,
                    **({} if isinstance(self, OpenAIStructuredGateway) else {"temperature": temperature}),
                    **self._reasoning_kwargs(task),
                    max_completion_tokens=max_tokens,
                    response_format={
                        "type": "json_schema",
                        "json_schema": {
                            "name": schema_name,
                            "strict": True,
                            "schema": model_schema,
                        },
                    },
                )
            except Exception as exc:
                record("ERROR", retry_count, attempt_started, error=f"{type(exc).__name__}: {exc}",
                       messages=messages, params=params)
                raise
            choice = response.choices[0]
            content = choice.message.content
            if choice.message.refusal:
                record("ERROR", retry_count, attempt_started, response=response, content=content,
                       error="Model refused the structured generation request.", messages=messages, params=params)
                raise StructuredOutputError("Model refused the structured generation request.")
            if choice.finish_reason == "length" or not content:
                errors = ["Model output was empty or truncated."]
            else:
                try:
                    parsed = json.loads(content)
                except json.JSONDecodeError as error:
                    parsed = None
                    errors = [f"Invalid JSON at character {error.pos}."]
                else:
                    errors = [
                        f"{'.'.join(map(str, error.absolute_path)) or '$'} violates {error.validator}"
                        for error in validator.iter_errors(parsed)
                    ]

            if not errors:
                record("OK", retry_count, attempt_started, response=response, content=content, messages=messages,
                       params=params)
                return StructuredModelResult(
                    data=parsed,
                    model_id=model_id,
                    latency_ms=round((time.perf_counter() - started) * 1000),
                    retry_count=retry_count,
                )
            record("ERROR", retry_count, attempt_started, response=response, content=content,
                   error="Schema validation failed: " + "; ".join(errors[:5]), messages=messages, params=params)
            if retry_count == self._max_invalid_output_retries:
                raise StructuredOutputError(
                    f"Structured output failed local schema validation after {retry_count + 1} attempt(s): "
                    + "; ".join(errors[:5])
                )
            messages.extend([
                {"role": "assistant", "content": content or ""},
                {
                    "role": "user",
                    "content": "이전 출력이 애플리케이션 JSON Schema를 통과하지 못했습니다. "
                    "같은 입력을 기준으로 오류를 수정해 JSON 객체만 반환하세요. 오류: "
                    + "; ".join(errors[:5]),
                },
            ])

        raise AssertionError("unreachable")


OPENAI_TASK_MODELS = {
    "initial_questions": ("OPENAI_MODEL_INITIAL_QUESTIONS", "gpt-6.1-terra"),
    "session_updates": ("OPENAI_MODEL_SESSION_UPDATES", "gpt-6-luna"),
    "judge_evaluation": ("OPENAI_MODEL_JUDGE_EVALUATION", "gpt-6.1-terra"),
    "feedback_audit": ("OPENAI_MODEL_FEEDBACK_AUDIT", "gpt-6.1-terra"),
}


class OpenAIStructuredGateway(BedrockStructuredGateway):
    """Explicit public OpenAI mode, sharing schema validation with Bedrock."""

    def __init__(self, *, timeout_seconds: float = 180.0, max_invalid_output_retries: int = 1) -> None:
        api_key = os.environ.get("OPENAI_API_KEY", "").strip()
        if not api_key:
            raise GatewayConfigurationError("Set OPENAI_API_KEY for the explicitly selected OpenAI provider.")
        if timeout_seconds <= 0 or max_invalid_output_retries < 0:
            raise ValueError("Invalid timeout or retry count")
        try:
            self._max_completion_tokens = int(os.environ.get("OPENAI_MAX_COMPLETION_TOKENS", "8192"))
            # 25-question batches (plus reasoning tokens) overflow 8192 and come back truncated.
            self._initial_max_completion_tokens = int(
                os.environ.get("OPENAI_MAX_COMPLETION_TOKENS_INITIAL", "32000"))
        except ValueError as error:
            raise GatewayConfigurationError("OPENAI_MAX_COMPLETION_TOKENS must be a positive integer.") from error
        if self._max_completion_tokens <= 0 or self._initial_max_completion_tokens <= 0:
            raise GatewayConfigurationError("OPENAI_MAX_COMPLETION_TOKENS must be a positive integer.")
        self._client = OpenAI(base_url="https://api.openai.com/v1", api_key=api_key,
                              timeout=timeout_seconds, max_retries=0)
        self._model_env = {task: setting[0] for task, setting in OPENAI_TASK_MODELS.items()}
        self._models = {task: os.environ.get(env_name, "").strip() or default
                        for task, (env_name, default) in OPENAI_TASK_MODELS.items()}
        self._max_invalid_output_retries = max_invalid_output_retries
        # In-session decisions (answer judgment, interruption, similarity) sit on the user's wait path:
        # 'low' halves Luna latency (~4.5s -> ~2.3s) with the same verdicts in our checks; 'none' degraded them.
        self._reasoning_effort = {task: os.environ.get(f"OPENAI_REASONING_EFFORT_{task.upper()}",
                                                       OPENAI_DEFAULT_REASONING_EFFORT.get(task, "")).strip()
                                  for task in OPENAI_TASK_MODELS}

    def _reasoning_kwargs(self, task: str) -> dict[str, Any]:
        effort = self._reasoning_effort.get(task)
        return {"reasoning_effort": effort} if effort else {}


OPENAI_DEFAULT_REASONING_EFFORT = {"session_updates": "low"}


def configured_gateway(*, force_local: bool = False):
    """Choose a provider explicitly; never switch after a failure."""
    if not force_local and os.environ.get("PTSSAM_INFERENCE_URL", "").strip():
        from .inference_client import InferenceClient
        return InferenceClient()
    provider = os.environ.get("PTSSAM_AI_PROVIDER", "bedrock").strip().lower()
    if provider == "openai":
        return OpenAIStructuredGateway()
    if provider == "bedrock":
        return BedrockStructuredGateway()
    raise GatewayConfigurationError("PTSSAM_AI_PROVIDER must be 'openai' or 'bedrock'.")
