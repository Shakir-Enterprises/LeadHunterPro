"""Shared JSON transport with an explicit request deadline and no hidden retries."""

from __future__ import annotations

import json
import re
from typing import Any, Callable
from urllib.parse import urlsplit

from app.core.config import refresh_runtime_keys, settings
from app.ai.deadline_transport import deadline_client
from app.ai.coordinator import ai_slot


def parse_json_object(raw: str | dict) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if not isinstance(raw, str):
        raise ValueError("AI response must be a JSON object")
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip(), flags=re.I)
    data = json.loads(cleaned)
    if not isinstance(data, dict):
        raise ValueError("AI response must be a JSON object")
    return data


def validate_schema(value: Any, schema: dict, path: str = "$") -> None:
    """Validate the schema subset used by the application, including fake transports."""
    expected = schema.get("type")
    if isinstance(expected, list):
        for kind in expected:
            try:
                validate_schema(value, {**schema, "type": kind}, path)
                return
            except ValueError:
                continue
        raise ValueError(f"{path}: expected {' or '.join(expected)}")
    kinds = {"object": dict, "array": list, "string": str, "boolean": bool,
             "number": (int, float), "integer": int, "null": type(None)}
    if expected in kinds and (not isinstance(value, kinds[expected])
                             or expected in {"number", "integer"} and isinstance(value, bool)):
        raise ValueError(f"{path}: expected {expected}")
    if "enum" in schema and value not in schema["enum"]:
        raise ValueError(f"{path}: value is not an allowed enum")
    if isinstance(value, str) and len(value) > schema.get('maxLength', len(value)):
        raise ValueError(f'{path}: string exceeds maxLength')
    if expected == "object":
        properties = schema.get("properties", {})
        if not set(schema.get("required", [])) <= set(value):
            raise ValueError(f"{path}: missing required fields")
        if schema.get("additionalProperties") is False and set(value) - set(properties):
            raise ValueError(f"{path}: unexpected fields")
        for key, item in value.items():
            if key in properties:
                validate_schema(item, properties[key], path + "." + key)
    if expected == "array":
        if len(value) > schema.get("maxItems", len(value)):
            raise ValueError(f"{path}: too many items")
        for index, item in enumerate(value):
            validate_schema(item, schema.get("items", {}), f"{path}[{index}]")


class JSONAsk:
    """Read the effective settings for every call, including runtime config edits."""

    def __init__(self, *, lane: str = "main", model: str | None = None) -> None:
        self.lane = lane
        self.model_override = model
        self.last_metadata: dict[str, Any] = {}

    def __call__(self, prompt: str) -> str:
        return json.dumps(self.generate_json("Return one JSON object.", prompt))

    def _native_request(self, payload: dict, timeout: float) -> dict:
        import httpx

        base = settings.AI_BASE_URL.rstrip("/")
        if base.endswith("/v1"):
            base = base[:-3]
        parsed = urlsplit(base)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.query or parsed.fragment:
            raise ValueError("Native AI base URL must be an HTTP(S) endpoint")
        key = (settings.AI_API_KEY_2 or settings.AI_API_KEY) if self.lane == "deep" else settings.AI_API_KEY
        headers = {"Authorization": "Bearer " + key} if key else {}
        with ai_slot(settings.AI_BASE_URL, payload["model"], lease_seconds=timeout+30), httpx.Client(timeout=timeout, follow_redirects=False) as client:
            response = client.post(base + "/api/chat", json=payload, headers=headers)
            response.raise_for_status()
            return response.json()

    def generate_json(self, system: str, prompt: str, *, schema: dict | None = None,
                      timeout: float | None = None, max_tokens: int = 512) -> dict[str, Any]:
        import openai

        refresh_runtime_keys()
        model = self.model_override or (settings.AI_MODEL_EMAIL if self.lane == "email" else settings.AI_MODEL_DEEP if self.lane == "deep" else "") or settings.AI_MODEL
        deadline = min(float(timeout if timeout is not None else settings.AI_TIMEOUT_S), float(settings.AI_TIMEOUT_S))
        if deadline <= 0:
            raise TimeoutError("AI request deadline exhausted")
        key = (settings.AI_API_KEY_2 or settings.AI_API_KEY) if self.lane == "deep" else settings.AI_API_KEY
        self.last_metadata = {"model": model, "transport": settings.AI_TRANSPORT,
                              "timeout_s": deadline, "sdk_retries": 0}
        response_format = {"type": "json_object"}
        if schema is not None:
            # Native schema mode already receives the grammar in `format`.
            # Repeating it in the prompt costs CPU prompt-evaluation time and
            # encourages small models to copy schema placeholders as answers.
            if settings.AI_TRANSPORT != "ollama" or not settings.AI_JSON_SCHEMA_ENABLED:
                prompt += "\n\nJSON schema: " + json.dumps(schema, separators=(',', ':'))
            if settings.AI_JSON_SCHEMA_ENABLED:
                response_format = {"type": "json_schema", "json_schema": {"name": "leadhunter_response", "strict": True, "schema": schema}}
        messages = [{"role": "system", "content": system}, {"role": "user", "content": prompt}]
        metrics = {}
        if settings.AI_TRANSPORT == "ollama":
            native = self._native_request({
                "model": model, "messages": messages, "stream": False,
                "format": schema if schema and settings.AI_JSON_SCHEMA_ENABLED else "json",
                "keep_alive": settings.AI_OLLAMA_KEEP_ALIVE_S,
                "options": {"temperature": .2, "top_p": .9, "top_k": 40, "repeat_penalty": 1.1,
                    "seed": settings.AI_OLLAMA_SEED, "num_ctx": settings.AI_OLLAMA_CONTEXT,
                    "num_thread": settings.AI_OLLAMA_THREADS, "num_predict": max_tokens},
            }, deadline)
            metrics = {name: native.get(name, 0) for name in ["total_duration", "load_duration",
                "prompt_eval_count", "prompt_eval_duration", "eval_count", "eval_duration"]}
            self.last_metadata.update(metrics, done_reason=native.get("done_reason", ""))
            if native.get("done_reason") == "length" or not native.get("done", False):
                raise ValueError("AI JSON response was truncated or unfinished")
            raw = native.get("message", {}).get("content", "")
        else:
            with openai.OpenAI(base_url=settings.AI_BASE_URL, api_key=key or "ollama", timeout=deadline,
                               max_retries=0, http_client=deadline_client(deadline)) as client:
                response = client.chat.completions.create(model=model, messages=messages,
                    response_format=response_format, temperature=0.2, max_tokens=max_tokens)
            if response.choices[0].finish_reason == "length":
                raise ValueError("AI JSON response was truncated")
            raw = response.choices[0].message.content or ""
        self.last_metadata.update(metrics)
        data = parse_json_object(raw)
        if schema:
            validate_schema(data, schema)
        return data


def invoke_json(ask: Callable | JSONAsk, system: str, prompt: str, *, schema: dict,
                timeout: float, max_tokens: int = 512) -> dict[str, Any]:
    structured = getattr(ask, "generate_json", None)
    if callable(structured):
        data = parse_json_object(structured(system, prompt, schema=schema, timeout=timeout, max_tokens=max_tokens))
    else:
        data = parse_json_object(ask(system + "\n\n" + prompt + "\n\nJSON schema: " + json.dumps(schema)))
    validate_schema(data, schema)
    return data

