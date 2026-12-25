import asyncio
from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from backend.ai_gateway import BudgetExceeded, Gateway, ModelOutputError, cost_usd


class Answer(BaseModel):
    value: int


class FakeClient:
    """Stands in for AsyncAnthropic; replies with each text in turn."""

    def __init__(self, *texts, stop_reason="end_turn"):
        self.texts, self.stop_reason, self.requests = list(texts), stop_reason, []
        self.messages = self

    def stream(self, **request):
        self.requests.append(request)
        text = self.texts.pop(0)
        message = {"content": [{"type": "thinking", "thinking": "", "signature": "s"}, {"type": "text", "text": text}],
                   "stop_reason": self.stop_reason, "usage": {"input_tokens": 1_000_000, "output_tokens": 0}}

        class Stream:
            async def __aenter__(self):
                await asyncio.sleep(0.01)
                return self

            async def __aexit__(self, *_):
                pass

            async def get_final_message(self):
                return SimpleNamespace(model_dump=lambda **_: message)

        return Stream()


REQUEST = dict(purpose="test", model="claude-sonnet-5-5", max_tokens=100, messages=[{"role": "user", "content": "hi"}])


def test_repeat_request_is_free_even_in_a_new_process(tmp_path):
    client = FakeClient("one")
    first = asyncio.run(Gateway(tmp_path, client).call(**REQUEST))
    again = asyncio.run(Gateway(tmp_path, client).call(**REQUEST))
    assert (first.cost_usd, first.cached) == (2.0, False)
    assert (again.text, again.cost_usd, again.cached) == ("one", 0.0, True)
    assert len(client.requests) == 1
    assert Gateway(tmp_path, client).spent() == 2.0


def test_identical_concurrent_requests_pay_once(tmp_path):
    client = FakeClient("one", "two")
    gateway = Gateway(tmp_path, client)

    async def both():
        return await asyncio.gather(gateway.call(**REQUEST), gateway.call(**REQUEST))

    asyncio.run(both())
    assert len(client.requests) == 1


def test_budget_blocks_new_calls_but_not_cached_ones(tmp_path):
    client = FakeClient("one", "two")
    gateway = Gateway(tmp_path, client, budget_usd=1.0)
    asyncio.run(gateway.call(**REQUEST))
    assert asyncio.run(gateway.call(**REQUEST)).cached
    with pytest.raises(BudgetExceeded):
        asyncio.run(gateway.call(**{**REQUEST, "max_tokens": 200}))
    assert len(client.requests) == 1


def test_extract_retries_with_the_validation_error(tmp_path):
    client = FakeClient('{"value": "x"}', '```json\n{"value": 3}\n```')
    assert asyncio.run(Gateway(tmp_path, client).extract(Answer, **REQUEST)).value == 3
    assert "value" in client.requests[1]["messages"][-1]["content"]


def test_truncated_reply_is_an_error_and_is_not_cached(tmp_path):
    client = FakeClient("{", "{", stop_reason="max_tokens")
    with pytest.raises(ModelOutputError, match="max_tokens"):
        asyncio.run(Gateway(tmp_path, client).extract(Answer, **REQUEST))
    assert not list((tmp_path / "llm_cache").glob("*.json"))


def test_haiku_costs_more_above_100k_prompt_tokens():
    assert cost_usd("claude-haiku-5-5", {"input_tokens": 100_000}) == pytest.approx(0.01)
    assert cost_usd("claude-haiku-5-5", {"input_tokens": 200_000}) == pytest.approx(0.10)
