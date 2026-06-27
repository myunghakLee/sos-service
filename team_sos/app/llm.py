"""K-EXAONE-236B-A23B 클라이언트 (Friendli AI, OpenAI 호환 chat completions).

설계 메모:
- LLM 추론은 외부 Friendli API에 위임한다 (구현계획서 §8-1 합의: 로컬 GPU 미사용).
- 정밀 추론이 필요한 단계는 enable_thinking=True, 단순 응답은 False 로 호출한다.
- 사용자 대면 응답은 stream=True 로 체감 속도를 높인다.
"""
from __future__ import annotations

import json
import time
from typing import Any, Dict, Iterable, List, Optional

import httpx

from . import config

Message = Dict[str, str]


class LLMError(RuntimeError):
    pass


class KExaoneClient:
    def __init__(
        self,
        token: Optional[str] = None,
        endpoint_id: Optional[str] = None,
        base_url: Optional[str] = None,
        timeout: float = 120.0,
    ) -> None:
        self.token = token or config.FRIENDLI_TOKEN
        self.endpoint_id = endpoint_id or config.FRIENDLI_ENDPOINT_ID
        self.base_url = (base_url or config.FRIENDLI_BASE_URL).rstrip("/")
        self.timeout = timeout
        if not self.token or not self.endpoint_id:
            raise LLMError("FRIENDLI_TOKEN / FRIENDLI_ENDPOINT_ID 가 설정되지 않았습니다.")

    # --- 내부 헬퍼 ---
    def _headers(self) -> Dict[str, str]:
        return {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
        }

    def _body(
        self,
        messages: List[Message],
        enable_thinking: bool,
        stream: bool,
        max_tokens: Optional[int],
        temperature: Optional[float],
        extra: Optional[Dict[str, Any]],
    ) -> Dict[str, Any]:
        body: Dict[str, Any] = {
            "model": self.endpoint_id,
            "messages": messages,
            "chat_template_kwargs": {"enable_thinking": enable_thinking},
            "stream": stream,
        }
        if max_tokens is not None:
            body["max_tokens"] = max_tokens
        if temperature is not None:
            body["temperature"] = temperature
        if extra:
            body.update(extra)
        return body

    # --- 비스트리밍 호출 ---
    def chat(
        self,
        messages: List[Message],
        *,
        enable_thinking: bool = False,
        max_tokens: Optional[int] = 1024,
        temperature: Optional[float] = 0.3,
        extra: Optional[Dict[str, Any]] = None,
        retries: int = 2,
    ) -> str:
        body = self._body(messages, enable_thinking, False, max_tokens, temperature, extra)
        url = f"{self.base_url}/chat/completions"
        last_err: Optional[Exception] = None
        for attempt in range(retries + 1):
            try:
                with httpx.Client(timeout=self.timeout) as client:
                    resp = client.post(url, headers=self._headers(), json=body)
                    resp.raise_for_status()
                    data = resp.json()
                    msg = data["choices"][0]["message"]
                    # enable_thinking 시 content 가 비고 reasoning_content 만 올 수 있음
                    content = msg.get("content") or msg.get("reasoning_content") or ""
                    if not content.strip():
                        raise ValueError("빈 응답(content)")
                    return content
            except (httpx.HTTPError, KeyError, ValueError, json.JSONDecodeError) as exc:
                last_err = exc
                if attempt < retries:
                    time.sleep(1.5 * (attempt + 1))
        raise LLMError(f"K-EXAONE 호출 실패: {last_err}")

    # --- 스트리밍 호출 (SSE 토큰 제너레이터) ---
    def stream(
        self,
        messages: List[Message],
        *,
        enable_thinking: bool = False,
        max_tokens: Optional[int] = 1024,
        temperature: Optional[float] = 0.3,
        extra: Optional[Dict[str, Any]] = None,
    ) -> Iterable[str]:
        body = self._body(messages, enable_thinking, True, max_tokens, temperature, extra)
        url = f"{self.base_url}/chat/completions"
        with httpx.Client(timeout=self.timeout) as client:
            with client.stream("POST", url, headers=self._headers(), json=body) as resp:
                resp.raise_for_status()
                for line in resp.iter_lines():
                    if not line or not line.startswith("data:"):
                        continue
                    payload = line[len("data:"):].strip()
                    if payload == "[DONE]":
                        break
                    try:
                        chunk = json.loads(payload)
                        delta = chunk["choices"][0].get("delta", {})
                        piece = delta.get("content")
                        if piece:
                            yield piece
                    except (json.JSONDecodeError, KeyError, IndexError):
                        continue

    # --- JSON 출력 강제 (구조화 추출용) ---
    def chat_json(
        self,
        messages: List[Message],
        *,
        enable_thinking: bool = True,
        max_tokens: Optional[int] = 1536,
        retries: int = 2,
    ) -> Any:
        """모델 응답에서 JSON 객체를 파싱한다. 코드펜스/잡음에 견고하게 동작."""
        last_err: Optional[Exception] = None
        msgs = list(messages)
        for attempt in range(retries + 1):
            raw = self.chat(
                msgs,
                enable_thinking=enable_thinking,
                max_tokens=max_tokens,
                temperature=0.1,
            )
            parsed = _extract_json(raw)
            if parsed is not None:
                return parsed
            last_err = ValueError(f"JSON 파싱 실패. 응답: {raw[:200]}")
            # 재시도 시 JSON만 출력하도록 강하게 지시
            msgs = list(messages) + [
                {"role": "assistant", "content": raw},
                {
                    "role": "user",
                    "content": "위 응답에서 유효한 JSON 객체 하나만, 코드펜스 없이 출력하세요.",
                },
            ]
        raise LLMError(f"JSON 추출 실패: {last_err}")


def _extract_json(text: str) -> Any:
    """텍스트에서 첫 번째 균형 잡힌 JSON 객체/배열을 추출해 파싱."""
    if not text:
        return None
    t = text.strip()
    # 코드펜스 제거
    if "```" in t:
        parts = t.split("```")
        for part in parts:
            p = part.strip()
            if p.startswith("json"):
                p = p[4:].strip()
            if p.startswith("{") or p.startswith("["):
                t = p
                break
    # 첫 균형 객체 스캔
    for opener, closer in (("{", "}"), ("[", "]")):
        start = t.find(opener)
        if start == -1:
            continue
        depth = 0
        in_str = False
        esc = False
        for i in range(start, len(t)):
            c = t[i]
            if in_str:
                if esc:
                    esc = False
                elif c == "\\":
                    esc = True
                elif c == '"':
                    in_str = False
                continue
            if c == '"':
                in_str = True
            elif c == opener:
                depth += 1
            elif c == closer:
                depth -= 1
                if depth == 0:
                    candidate = t[start : i + 1]
                    try:
                        return json.loads(candidate)
                    except json.JSONDecodeError:
                        break
    try:
        return json.loads(t)
    except json.JSONDecodeError:
        return _repair_truncated_json(t)


def _repair_truncated_json(text: str) -> Any:
    """Parse a JSON object/array that was cut off after completed top-level fields.

    The LLM occasionally emits a valid object prefix and then truncates while
    writing the final field. We only keep fields that were completed before a
    top-level comma; incomplete trailing values are discarded instead of guessed.
    """
    starts = [(idx, opener) for opener in ("{", "[") if (idx := text.find(opener)) >= 0]
    if not starts:
        return None
    start, opener = min(starts, key=lambda item: item[0])
    root_closer = "}" if opener == "{" else "]"
    pairs = {"{": "}", "[": "]"}
    closing = set(pairs.values())
    stack: List[str] = []
    in_str = False
    esc = False
    safe_end: Optional[int] = None

    for i in range(start, len(text)):
        c = text[i]
        if in_str:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
            continue
        if c == '"':
            in_str = True
        elif c in pairs:
            stack.append(pairs[c])
        elif c in closing:
            if not stack or c != stack[-1]:
                break
            stack.pop()
            if not stack:
                break
        elif c == "," and len(stack) == 1:
            safe_end = i

    if safe_end is None:
        return None
    candidate = text[start:safe_end].rstrip() + root_closer
    try:
        return json.loads(candidate)
    except json.JSONDecodeError:
        return None


# 모듈 수준 싱글턴 (지연 초기화)
_client: Optional[KExaoneClient] = None


def get_client() -> KExaoneClient:
    global _client
    if _client is None:
        _client = KExaoneClient()
    return _client
