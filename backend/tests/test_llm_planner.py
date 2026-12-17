"""可选 LLM 规划器与运行边界测试（P1，M4）。"""
from __future__ import annotations

import time

import pytest

from app.agent.deterministic_planner import DeterministicPlanner
from app.agent.llm_planner import LlmPlanner, MockModelClient
from app.agent.orchestrator import AgentOrchestrator, RunEnvelopeExceeded
from app.agent.state import Run, demo_now
from tests.test_deterministic_planner import _confirmed_input, _demo_options


def test_llm_planner_falls_back_without_consent():
    planner = LlmPlanner(client=MockModelClient(preference="shorter commute"))
    outcome = planner.plan(
        _confirmed_input(), _demo_options(), now=demo_now(), model_consent=False,
    )
    assert outcome.model_calls == 0
    assert outcome.cost_usd == "0.00"
    assert outcome.draft.validation.budget.grand_total == "4800.00"  # H-07 基线


def test_llm_planner_falls_back_without_client():
    planner = LlmPlanner(client=None)
    outcome = planner.plan(
        _confirmed_input(), _demo_options(), now=demo_now(), model_consent=True,
    )
    assert outcome.model_calls == 0
    assert outcome.draft.validation.budget.grand_total == "4800.00"


def test_llm_planner_applies_suggestion_and_reports_cost():
    planner = LlmPlanner(client=MockModelClient(preference="shorter commute", cost_usd="0.01"))
    outcome = planner.plan(
        _confirmed_input(), _demo_options(), now=demo_now(), model_consent=True,
    )
    # LLM 建议 “shorter commute” -> 确定性规划器选 H-09（4850 / 余量 150）
    assert outcome.model_calls == 1
    assert outcome.cost_usd == "0.01"
    assert outcome.draft.validation.status == "Valid against evidence"
    assert outcome.draft.validation.budget.grand_total == "4850.00"
    assert outcome.draft.validation.budget.headroom == "150.00"


def test_llm_planner_falls_back_when_client_raises():
    class BrokenClient:
        def suggest(self, payload, options):
            raise RuntimeError("provider down")

    planner = LlmPlanner(client=BrokenClient())
    outcome = planner.plan(
        _confirmed_input(), _demo_options(), now=demo_now(), model_consent=True,
    )
    assert outcome.model_calls == 0
    assert outcome.draft.validation.budget.grand_total == "4800.00"


def _orchestrator() -> AgentOrchestrator:
    return AgentOrchestrator(
        planner=DeterministicPlanner(),
        load_options=lambda *a, **k: _demo_options(),
    )


def test_envelope_external_call_limit():
    orch = _orchestrator()
    run = Run(run_id="r", trip_id="t", input_version_id="i", external_calls_count=12)
    with pytest.raises(RunEnvelopeExceeded):
        orch._check_envelope(run)


def test_envelope_model_call_limit():
    orch = _orchestrator()
    run = Run(run_id="r", trip_id="t", input_version_id="i", model_calls_count=4)
    with pytest.raises(RunEnvelopeExceeded):
        orch._check_envelope(run)


def test_envelope_cost_limit():
    orch = _orchestrator()
    run = Run(run_id="r", trip_id="t", input_version_id="i", estimated_cost_usd="0.10")
    with pytest.raises(RunEnvelopeExceeded):
        orch._check_envelope(run)


def test_envelope_timeout():
    orch = _orchestrator()
    orch._deadline = time.monotonic() - 1
    run = Run(run_id="r", trip_id="t", input_version_id="i")
    with pytest.raises(RunEnvelopeExceeded):
        orch._check_envelope(run)


def test_run_times_out_and_returns_needs_attention():
    orch = AgentOrchestrator(
        planner=DeterministicPlanner(),
        load_options=lambda *a, **k: _demo_options(),
    )
    run, draft = orch.run(
        trip_id="t", input_version_id="i", confirmed=_confirmed_input(),
        now=demo_now(), deadline=time.monotonic() - 1,
    )
    assert run.status == "Needs attention"
    assert run.failure_reason == "Run timed out."
    assert draft is None


def test_deepseek_model_client_filters_hallucinated_ids_and_redacts_meeting_title():
    import json
    import httpx
    from app.agent.llm_planner import DeepSeekModelClient
    from app.services.deepseek_client import DeepSeekClient

    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "choices": [{
                    "message": {
                        "content": json.dumps({
                            "transport_source_id": "FAKE-FLIGHT-999",  # hallucinated ID must be ignored
                            "lodging_source_id": "H-09",               # valid ID
                            "preference": "shorter commute",
                            "rationale": "Selected H-09 for a shorter office commute.",
                        })
                    }
                }],
                "usage": {"prompt_tokens": 200, "completion_tokens": 50},
            },
        )

    ds = DeepSeekClient(
        api_key="test-key",
        base_url="https://api.deepseek.test",
        client=httpx.Client(transport=httpx.MockTransport(handler), base_url="https://api.deepseek.test"),
    )
    planner = LlmPlanner(client=DeepSeekModelClient(client=ds))
    outcome = planner.plan(_confirmed_input(), _demo_options(), now=demo_now(), model_consent=True)

    # Privacy check: meeting title/location redacted before sending to DeepSeek
    sent_text = captured["body"]["messages"][1]["content"]
    assert "Tokyo office" not in sent_text
    assert "<redacted>" in sent_text

    # Valid lodging ID accepted; hallucinated flight ID ignored so real T-12 is kept
    assert outcome.model_calls == 1
    assert outcome.cost_usd == "0.01"
    assert outcome.draft.validation.status == "Valid against evidence"
    source_ids = {s.source_id for s in outcome.draft.evidence}
    assert "T-12" in source_ids
    assert "H-09" in source_ids
    assert "FAKE-FLIGHT-999" not in source_ids
