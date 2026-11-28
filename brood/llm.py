from __future__ import annotations

import copy
import math
from collections import deque

from .sprites_adapter import AdapterError, Gateway


class OpenRouter:
    is_fake = False

    def __init__(self, gateway: Gateway, model: str, max_usd_per_million_tokens: float):
        if not model or not math.isfinite(max_usd_per_million_tokens) or max_usd_per_million_tokens <= 0:
            raise ValueError("explicit model and conservative pricing bound required")
        self.gateway, self.model = gateway, model
        self.rate = max_usd_per_million_tokens / 1_000_000

    def reserve_cost(self, tokens: int) -> float:
        return tokens * self.rate

    def complete(self, messages: list[dict], max_tokens: int, seed: int = 0) -> dict:
        response = self.gateway.request("POST", "/v1/chat/completions", {
            "model": self.model, "messages": messages, "max_tokens": max_tokens,
            "seed": seed, "temperature": 0, "usage": {"include": True}})
        try:
            usage = response["usage"]
            tokens, cost = usage["total_tokens"], float(usage["cost"])
            content = response["choices"][0]["message"]["content"]
            if type(tokens) is not int or tokens <= 0 or not math.isfinite(cost) or cost < 0 or not isinstance(content, str):
                raise ValueError
            return {"content": content, "tokens": tokens, "cost_usd": cost}
        except (KeyError, IndexError, TypeError, ValueError):
            raise AdapterError("model response missing validated content/usage/cost") from None


class LocalFake:
    is_fake = True
    model = "local-fake"

    def __init__(self, responses: list[dict]):
        self.responses = deque(copy.deepcopy(responses))
        self.calls: list = []

    def reserve_cost(self, tokens: int) -> float:
        return 0.0

    def complete(self, messages: list[dict], max_tokens: int, seed: int = 0) -> dict:
        self.calls.append(copy.deepcopy(messages))
        if not self.responses:
            raise AdapterError("fake responses exhausted")
        return self.responses.popleft()
