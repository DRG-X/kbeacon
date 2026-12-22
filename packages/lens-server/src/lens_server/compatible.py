"""Experimental, reviewed Chat Completions transport for the bounded Copilot."""

import json
import os
import re
from collections.abc import Callable
from decimal import ROUND_CEILING
from typing import Literal
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

from pydantic import BaseModel, ConfigDict, Field, model_validator

from lens_server.anthropic import (
    MAX_REQUEST_BYTES,
    MAX_RESPONSE_BYTES,
    SYSTEM,
    TOKEN_OVERHEAD,
    TOOLS,
    AnthropicProvider,
    NoRedirect,
    Rate,
)
from lens_server.copilot import (
    MAX_OUTPUT_TOKENS,
    ProviderInput,
    ProviderReviewDenied,
    ProviderTurn,
    ProviderTurnError,
    Usage,
    investigation_stopped,
)
from lens_server.credentials import read_key
from lens_server.provider_budget import DailySpendLedger

OPENAI = "https://api.openai.com/v1"
OPENROUTER = "https://openrouter.ai/api/v1"


class CompatibleConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    provider: Literal["openai"]
    base_url: str
    model: str = Field(pattern=r"^[a-zA-Z0-9_./:-]{1,120}$")
    input_usd_per_million: Rate
    output_usd_per_million: Rate
    daily_cap_microusd: int = Field(ge=0, le=10**12, strict=True)
    timeout_s: float = Field(default=12, gt=0, le=60, allow_inf_nan=False)
    cache_explanations: bool = False

    @property
    def local(self) -> bool:
        return self.base_url.startswith("http://127.0.0.1:")

    @model_validator(mode="after")
    def validate_endpoint(self):
        if self.base_url in (OPENAI, OPENROUTER):
            if min(self.input_usd_per_million, self.output_usd_per_million) <= 0:
                raise ValueError("Remote service rates must be positive")
        else:
            match = re.fullmatch(
                r"http://127\.0\.0\.1:([1-9][0-9]{0,4})/v1", self.base_url
            )
            if not match or int(match[1]) > 65535:
                raise ValueError("Unsupported provider base URL")
        return self

    def key(self):
        if self.local:
            return None
        if os.getenv("OPENAI_BASE_URL", OPENAI) != self.base_url:
            raise ValueError(
                "Set OPENAI_BASE_URL to the reviewed destination before sharing a key"
            )
        key = read_key("openai")
        if not key or not re.fullmatch(r"[!-~]+", key):
            raise ValueError(
                "Configure OPENAI_API_KEY or save the matching key in Settings"
            )
        return key


def _send(request: Request, timeout_s: float) -> bytes:
    with build_opener(ProxyHandler({}), NoRedirect()).open(
        request, timeout=timeout_s
    ) as response:
        return response.read(MAX_RESPONSE_BYTES + 1)


class CompatibleProvider:
    def __init__(
        self,
        config: CompatibleConfig,
        *,
        review: Callable[[bytes], bool],
        ledger: DailySpendLedger,
        transport: Callable[[Request, float], bytes] = _send,
    ):
        self.config = config
        self._review = review
        self._ledger = ledger
        self._transport = transport
        self.maximum_turn_cost_microusd = self._cost(
            MAX_REQUEST_BYTES + TOKEN_OVERHEAD, MAX_OUTPUT_TOKENS
        )

    def _cost(self, prompt: int, completion: int) -> int:
        amount = (
            prompt * self.config.input_usd_per_million
            + completion * self.config.output_usd_per_million
        )
        return int(amount.to_integral_value(rounding=ROUND_CEILING))

    def explanation_cache_namespace(self) -> str:
        return json.dumps(
            ("chat-completions", self.config.base_url, self.config.model, SYSTEM, TOOLS)
        )

    def request_bytes(self, payload: ProviderInput) -> bytes:
        brief = payload.model_dump(
            mode="json", exclude={"observations", "correction", "instructions"}
        )
        brief["remaining_reads"] += len(payload.observations)
        messages = [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": json.dumps(brief, sort_keys=True)},
        ]
        for obs in payload.observations:
            req = obs.request
            if req is None or req.turn_id is None:
                raise ValueError("Missing call ID")
            args = req.model_dump_json(
                exclude={"type", "name", "turn_id"}, exclude_defaults=True
            )
            call = {
                "id": req.turn_id,
                "type": "function",
                "function": {"name": req.name, "arguments": args},
            }
            messages.extend(
                [
                    {"role": "assistant", "tool_calls": [call]},
                    {
                        "role": "tool",
                        "tool_call_id": req.turn_id,
                        "content": obs.model_dump_json(
                            exclude={"request"}, exclude_none=True
                        ),
                    },
                ]
            )
        if payload.correction:
            messages.append({"role": "user", "content": payload.correction})
        tools = [
            {
                "type": "function",
                "function": {
                    "name": t["name"],
                    "description": t["description"],
                    "parameters": t["input_schema"],
                },
            }
            for t in TOOLS
        ]
        body = {
            "model": self.config.model,
            "messages": messages,
            "max_tokens": MAX_OUTPUT_TOKENS,
            "tools": tools,
            "parallel_tool_calls": False,
            "tool_choice": "required"
            if payload.remaining_reads
            else {"type": "function", "function": {"name": "submit_answer"}},
        }
        wire = json.dumps(body, ensure_ascii=True, separators=(",", ":")).encode(
            "ascii"
        )
        if len(wire) > MAX_REQUEST_BYTES:
            raise ValueError("Request exceeds local wire limit")
        return wire

    def complete(self, payload: ProviderInput) -> ProviderTurn:
        wire = self.request_bytes(payload)
        request = Request(
            self.config.base_url + "/chat/completions",
            data=wire,
            headers={"Content-Type": "application/json"},
        )
        key = self.config.key()
        if key:
            request.add_unredirected_header("Authorization", "Bearer " + key)
        reservation = self._ledger.reserve(self.maximum_turn_cost_microusd)
        try:
            if (
                investigation_stopped()
                or not self._review(wire)
                or investigation_stopped()
            ):
                raise ProviderReviewDenied()
        except BaseException:
            self._ledger.settle(reservation, 0)
            raise
        try:
            raw = self._transport(request, self.config.timeout_s)
        except HTTPError as error:
            if error.code in (401, 403):
                raise ValueError(
                    "Provider rejected the API key or its permissions"
                ) from None
            if error.code == 429:
                raise ValueError("Provider rate or usage limit reached") from None
            raise ValueError("Chat Completions request failed") from None
        if len(raw) > MAX_RESPONSE_BYTES:
            raise ValueError("Response exceeds local wire limit")
        reply = json.loads(raw)
        prompt = reply["usage"]["prompt_tokens"]
        completion = reply["usage"]["completion_tokens"]
        if any(type(n) is not int or n < 0 for n in (prompt, completion)):
            raise ValueError("Invalid Chat Completions token counts")
        cost = self._cost(prompt, completion)
        self._ledger.settle(reservation, cost)
        usage = Usage(
            provider_calls=1,
            input_tokens=prompt,
            output_tokens=completion,
            cost_microusd=cost,
        )
        try:
            [choice] = reply["choices"]
            [call] = choice["message"]["tool_calls"]
            if call["type"] != "function" or cost > self.maximum_turn_cost_microusd:
                raise ValueError("Unexpected call or charge")
            fn = call["function"]
            result = AnthropicProvider._parse_turn(
                {
                    "id": call["id"],
                    "name": fn["name"],
                    "input": json.loads(fn["arguments"]),
                },
                payload,
            )
        except (KeyError, TypeError, ValueError) as error:
            raise ProviderTurnError(
                "Invalid Chat Completions selection or cost", usage
            ) from error
        return ProviderTurn(
            response=result,
            input_tokens=prompt,
            output_tokens=completion,
            cost_microusd=cost,
        )
