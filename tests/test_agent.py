import json

import httpx
from openai import OpenAI
import pytest

from runreview.agent import Answer, FakeProvider, OpenAIProvider, Reply, ToolCall, Toolbox, investigate, fixed_checklist
from runreview.comparison import compare
from runreview.reporting import build_report
from test_comparison import REGISTRY, make_run, rule_set


def setup_box():
    baseline = make_run("base", params={"min_samples_leaf": 5})
    candidate = make_run("next", params={"min_samples_leaf": 1}, slice_metrics={
        "label_8": {"recall": "0.6944444444444444", "support": 36, "true_positive": 25},
    })
    return Toolbox(compare(candidate, baseline, rule_set(), REGISTRY), baseline, candidate)


@pytest.mark.parametrize("model", ["fake-v1", "fake-repair"])
def test_valid_tool_result_and_repair_become_grounded_findings(model):
    box = setup_box()
    result = investigate(box, FakeProvider(model), lambda kind: True)
    report = build_report(box.comparison, result.findings, result.evidence)
    assert report.report_mode == "agent_enriched"
    assert report.findings[-1].finding_code == "config_change"
    assert "5 变为 1" in report.findings[-1].message
    assert result.stats["model_calls"] == (3 if model == "fake-repair" else 2)
    assert result.stats["tool_calls"] == 2
    assert "threshold_exceeded" in {item.finding_code for item in report.findings}


@pytest.mark.parametrize("model,reason,calls", [
    ("fake-timeout", "model_timeout", 1), ("fake-invalid", "invalid_evidence_reference", 2),
])
def test_fallback_still_delivers_rule_report(model, reason, calls):
    box = setup_box()
    result = investigate(box, FakeProvider(model), lambda kind: True)
    report = build_report(box.comparison, result.findings, result.evidence, fallback_reason=result.fallback_reason)
    assert report.report_mode == "rules_fallback"
    assert report.fallback_reason == reason
    assert result.stats["model_calls"] == calls
    assert "threshold_exceeded" in {item.finding_code for item in report.findings}


def test_validation_rejects_unscoped_or_wrong_evidence():
    box = setup_box()
    draft = {"finding_code": "config_change", "suggested_action": "rerun_one_parameter"}
    for refs in (["other-review-evidence"], ["scope-split_fingerprint"]):
        with pytest.raises(ValueError):
            box.validate(Answer.model_validate({"findings": [draft | {"evidence_ids": refs}]}))
    with pytest.raises(ValueError):
        box.call("get_run_config", json.dumps({"side": "candidate", "fields": ["secret"]}))


def test_fixed_checklist_can_find_same_configuration_facts():
    result = fixed_checklist(setup_box())
    assert result.stats["model_calls"] == 0
    assert result.findings[0].finding_code == "config_change"


def test_overwide_batch_keeps_verified_evidence_and_forces_a_final_answer():
    remaining = {"tool": 4, "model": 4}

    def reserve(kind):
        if not remaining[kind]:
            return False
        remaining[kind] -= 1
        return True

    class OverwideProvider:
        def reply(self, messages, *, allow_tools=True):
            if len(messages) == 2:
                assert allow_tools
                return Reply(calls=[
                    *(ToolCall(str(i), "get_comparison", '{"metric_key":"accuracy"}') for i in range(4)),
                    *(ToolCall(side, "get_run_config", json.dumps({"side": side, "fields": ["min_samples_leaf"]}))
                      for side in ("baseline", "candidate")),
                ])
            assert not allow_tools
            tool_results = [json.loads(item["content"]) for item in messages if item["role"] == "tool"]
            assert sum("error" in item for item in tool_results) == 2
            evidence = [item["evidence_id"] for item in tool_results if item.get("kind") == "config"]
            return Reply(text=json.dumps({"findings": [{"finding_code": "config_change", "evidence_ids": evidence,
                                                        "suggested_action": "rerun_one_parameter"}], "summary_focus": ["investigation"]}))

    result = investigate(setup_box(), OverwideProvider(), reserve)
    assert result.fallback_reason is None
    assert result.stats["tool_calls"] == 4
    assert result.stats["model_calls"] == 2
    assert result.findings[0].subject == "min_samples_leaf"
    assert result.summary_focus == ["investigation"]


def test_compatible_provider_round_trips_tool_calls_and_counts_reported_usage(monkeypatch):
    requests = []

    def respond(request):
        body = json.loads(request.content)
        requests.append(body)
        assert request.url.path == "/v1/chat/completions"
        assert body["model"] == "connector-fixture"
        assert {item["function"]["name"] for item in body["tools"]} == {
            "get_comparison", "get_slice_metrics", "get_run_config",
        }
        if len(requests) == 1:
            message = {
                "role": "assistant", "content": None,
                "tool_calls": [{
                    "id": side, "type": "function",
                    "function": {
                        "name": "get_run_config",
                        "arguments": json.dumps({"side": side, "fields": ["min_samples_leaf"]}),
                    },
                } for side in ("baseline", "candidate")],
            }
        else:
            tool_messages = [item for item in body["messages"] if item["role"] == "tool"]
            assert [item["tool_call_id"] for item in tool_messages] == ["baseline", "candidate"]
            facts = [json.loads(item["content"]) for item in tool_messages]
            assert facts[0]["data"]["values"] == {"min_samples_leaf": 5}
            assert facts[1]["data"]["values"] == {"min_samples_leaf": 1}
            message = {"role": "assistant", "content": json.dumps({"findings": [{
                "finding_code": "config_change", "suggested_action": "rerun_one_parameter",
                "evidence_ids": [fact["evidence_id"] for fact in facts],
            }]})}
        return httpx.Response(200, json={
            "id": f"mock-call-{len(requests)}", "object": "chat.completion", "created": 1,
            "model": "connector-fixture",
            "choices": [{"index": 0, "finish_reason": "stop", "message": message}],
            "usage": {"prompt_tokens": 25, "completion_tokens": 7, "total_tokens": 32},
        })

    with httpx.Client(transport=httpx.MockTransport(respond)) as transport:
        monkeypatch.setenv("RUNREVIEW_MODEL_API_KEY", "local-test-placeholder")
        monkeypatch.setattr("openai.OpenAI", lambda **settings: OpenAI(http_client=transport, **settings))
        adapter = OpenAIProvider("connector-fixture", "http://provider.invalid/v1", 1)
        result = investigate(setup_box(), adapter, lambda kind: True)
    assert len(requests) == 2
    assert result.fallback_reason is None
    assert result.stats["usage_reported_calls"] == 2
    assert (result.stats["input_tokens"], result.stats["output_tokens"]) == (50, 14)
    assert result.findings[0].finding_code == "config_change"


def test_compatible_provider_timeout_uses_the_rule_fallback(monkeypatch):
    def timeout(request):
        raise httpx.ReadTimeout("fixture timeout", request=request)

    with httpx.Client(transport=httpx.MockTransport(timeout)) as transport:
        monkeypatch.setenv("RUNREVIEW_MODEL_API_KEY", "local-test-placeholder")
        monkeypatch.setattr("openai.OpenAI", lambda **settings: OpenAI(http_client=transport, **settings))
        box = setup_box()
        adapter = OpenAIProvider("connector-fixture", "http://provider.invalid/v1", 1)
        result = investigate(box, adapter, lambda kind: True)
    report = build_report(box.comparison, result.findings, result.evidence, fallback_reason=result.fallback_reason)
    assert result.stats["model_calls"] == 1
    assert report.report_mode == "rules_fallback"
    assert report.fallback_reason == "model_timeout"
