"""One thin client for any OpenAI-compatible server: Ollama on a laptop, or a hosted free tier."""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field


@dataclass
class Reply:
    text: str = ""
    tool_calls: list[dict] = field(default_factory=list)  # [{id, name, args}]
    tokens_in: int = 0
    tokens_out: int = 0
    seconds: float = 0.0


class ModelUnavailable(RuntimeError):
    pass


class LLM:
    def __init__(self, base_url: str, model: str, api_key: str = "local", temperature: float = 0.2, seed: int = 0):
        from openai import OpenAI

        self.client = OpenAI(base_url=base_url, api_key=api_key, timeout=600, max_retries=0)
        self.model, self.temperature, self.seed = model, temperature, seed
        self.served_as = os.getenv("LLM_SERVED_AS") or model  # a local alias with its own thread settings

    @classmethod
    def from_env(cls) -> LLM | None:
        if not os.getenv("LLM_BASE_URL"):
            return None
        return cls(
            os.environ["LLM_BASE_URL"],
            os.getenv("LLM_MODEL", "qwen3:4b-instruct"),
            os.getenv("LLM_API_KEY") or "local",
            float(os.getenv("LLM_TEMPERATURE", "0.2")),
            int(os.getenv("LLM_SEED", "0")),
        )

    def chat(self, messages: list[dict], tools: list[dict] | None = None, schema: dict | None = None,
             max_tokens: int = 400) -> Reply:  # fmt: skip
        import openai

        kw: dict = {"model": self.served_as, "messages": messages, "temperature": self.temperature,
                    "seed": self.seed, "max_tokens": max_tokens}  # fmt: skip
        if tools:
            kw["tools"] = tools
        if schema:
            kw["response_format"] = {"type": "json_schema", "json_schema": {"name": "answer", "schema": schema}}
        last: Exception | None = None
        for attempt in range(4):
            start = time.perf_counter()
            try:
                r = self.client.chat.completions.create(**kw)
                break
            except (openai.APIConnectionError, openai.RateLimitError, openai.InternalServerError) as e:
                last = e
                kw["seed"] = self.seed + 1000 * (attempt + 1)  # the same seed would repeat a malformed reply
                time.sleep(min(2**attempt, 20))
        else:
            raise ModelUnavailable(f"The model did not answer after 4 tries: {last}")
        msg = r.choices[0].message
        calls = []
        for c in msg.tool_calls or []:
            try:
                args = json.loads(c.function.arguments or "{}")
            except json.JSONDecodeError:
                args = {}
            calls.append({"id": c.id, "name": c.function.name, "args": args if isinstance(args, dict) else {}})
        u = r.usage
        return Reply(msg.content or "", calls, u.prompt_tokens if u else 0, u.completion_tokens if u else 0,
                     round(time.perf_counter() - start, 3))  # fmt: skip

    def embed(self, texts: list[str]) -> list[list[float]]:
        model = os.getenv("EMBED_MODEL", "all-minilm")
        return [d.embedding for d in self.client.embeddings.create(model=model, input=texts).data]
