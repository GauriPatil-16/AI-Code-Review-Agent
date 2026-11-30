import json
from unittest.mock import AsyncMock

import httpx
import pytest

from app.core.config import get_settings
from app.services.groq_service import GroqService, ServiceError
from app.services import workflow_service as workflow


@pytest.fixture
def fallback(client, monkeypatch):
    config = get_settings()
    monkeypatch.setattr(config, "gemini_api_key", "private-gemini-test-key")
    monkeypatch.setattr(config, "gemini_model", "gemini-3.5-flash-lite")
    monkeypatch.setattr(config, "gemini_fallback_enabled", True)
    state = {
        "calls": [],
        "status": 200,
        "text": '{"answer":"fallback"}',
        "finish": "STOP",
        "network": None,
    }
    original = httpx.AsyncClient

    def handler(request):
        state["calls"].append(request)
        assert request.url.host == "generativelanguage.googleapis.com"
        assert "private-gemini-test-key" not in str(request.url)
        assert request.headers["x-goog-api-key"] == "private-gemini-test-key"
        if state["network"]:
            raise state["network"]("private provider diagnostic", request=request)
        if request.method == "GET":
            return httpx.Response(
                state["status"],
                json={"supportedGenerationMethods": ["generateContent"]},
            )
        if state["status"] != 200:
            return httpx.Response(
                state["status"],
                json={
                    "error": {
                        "message": "private-gemini-test-key private provider diagnostic"
                    }
                },
            )
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "finishReason": state["finish"],
                        "content": {
                            "parts": [
                                {"text": "private thinking", "thought": True},
                                {"text": state["text"]},
                            ]
                        },
                    }
                ],
                "usageMetadata": {
                    "promptTokenCount": 10,
                    "candidatesTokenCount": 4,
                    "totalTokenCount": 18,
                },
            },
        )

    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: original(transport=httpx.MockTransport(handler), **kwargs),
    )
    primary = AsyncMock(side_effect=ServiceError("Groq rate limit reached.", 429))
    monkeypatch.setattr(GroqService, "_groq_complete", primary)
    return state, primary


@pytest.mark.asyncio
async def test_primary_success_never_calls_fallback(fallback):
    state, primary = fallback
    primary.side_effect = None
    primary.return_value = "primary answer"
    service = GroqService()
    assert await service._complete([]) == "primary answer"
    assert service.last_provider == "groq" and not state["calls"]


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [429, 502, 503, 504])
async def test_provider_failure_switches_once_and_preserves_prompt(fallback, status):
    state, primary = fallback
    primary.side_effect = ServiceError("Groq unavailable.", status)
    messages = [
        {"role": "system", "content": "Review safely"},
        {"role": "user", "content": "original"},
        {"role": "assistant", "content": "earlier answer"},
        {"role": "user", "content": "repair"},
        {"role": "user", "content": "schema"},
    ]
    service = GroqService()
    assert await service._complete(messages, structured=True) == state["text"]
    assert service.last_provider == "gemini" and len(state["calls"]) == 1
    body = json.loads(state["calls"][0].content)
    assert body["generationConfig"]["responseMimeType"] == "application/json"
    assert body["systemInstruction"]["parts"] == [{"text": "Review safely"}]
    assert [turn["role"] for turn in body["contents"]] == ["user", "model", "user"]
    assert body["contents"][-1]["parts"] == [{"text": "repair"}, {"text": "schema"}]
    primary.assert_awaited_once_with(messages, True)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "setting,value", [("gemini_fallback_enabled", False), ("gemini_api_key", "")]
)
async def test_unconfigured_or_disabled_fallback_preserves_original_error(
    fallback, monkeypatch, setting, value
):
    state, _ = fallback
    monkeypatch.setattr(get_settings(), setting, value)
    with pytest.raises(ServiceError, match="Groq rate limit"):
        await GroqService()._complete([])
    assert not state["calls"]


@pytest.mark.asyncio
async def test_input_size_failure_does_not_switch_providers(fallback):
    state, primary = fallback
    primary.side_effect = ServiceError("Input too large", 413)
    with pytest.raises(ServiceError) as error:
        await GroqService()._complete([])
    assert error.value.status_code == 413 and not state["calls"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status,expected", [(401, 503), (403, 503), (429, 429), (500, 502), (302, 502)]
)
async def test_both_providers_fail_without_leaking_secrets_or_looping(
    fallback, status, expected
):
    state, primary = fallback
    state["status"] = status
    with pytest.raises(ServiceError) as caught:
        await GroqService()._complete([])
    assert caught.value.status_code == expected
    assert "Gemini fallback failed" in str(caught.value)
    assert "private" not in str(caught.value)
    assert len(state["calls"]) == 1 and primary.await_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error,expected", [(httpx.ConnectError, 503), (httpx.ReadTimeout, 504)]
)
async def test_fallback_network_errors_are_safe(fallback, error, expected):
    state, _ = fallback
    state["network"] = error
    with pytest.raises(ServiceError) as caught:
        await GroqService()._complete([])
    assert caught.value.status_code == expected and "private" not in str(caught.value)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "finish,text", [("MAX_TOKENS", "partial"), ("SAFETY", "blocked"), ("STOP", "")]
)
async def test_incomplete_or_blocked_fallback_results_are_rejected(
    fallback, finish, text
):
    state, _ = fallback
    state["finish"], state["text"] = finish, text
    with pytest.raises(ServiceError):
        await GroqService()._complete([])


@pytest.mark.asyncio
async def test_fallback_review_uses_existing_validation_and_actual_source(
    fallback, ai_result
):
    state, _ = fallback
    state["text"] = ai_result.model_dump_json()
    result = await GroqService().review({"files": []})
    assert result.findings[0].source == "gemini"
    state["text"] = "{}"
    with pytest.raises(ServiceError, match="invalid review"):
        await GroqService().review({})
    assert len(state["calls"]) == 3  # Includes the bounded schema-repair attempt.


@pytest.mark.asyncio
async def test_workflow_records_actual_fallback_and_redacts_key(fallback):
    run_id = workflow.create_run("code")
    context = workflow.current_run.set(run_id)
    try:
        await GroqService()._complete([])
        workflow.emit(
            stage="review", status="Completed", detail="private-gemini-test-key"
        )
    finally:
        workflow.current_run.reset(context)
    result = workflow.snapshot(run_id)
    assert (
        result["metrics"]["ai_provider"] == "Gemini"
        and result["metrics"]["fallback_used"]
    )
    assert result["metrics"]["provider_tokens"] == {
        "Gemini": {"prompt_tokens": 10, "completion_tokens": 4, "total_tokens": 18}
    }
    assert "private-gemini-test-key" not in json.dumps(result)


@pytest.mark.asyncio
async def test_status_accepts_available_fallback_without_generating(
    fallback, monkeypatch
):
    state, _ = fallback
    monkeypatch.setattr(
        GroqService,
        "_groq_connection_status",
        AsyncMock(return_value=(False, "Unavailable")),
    )
    connected, description = await GroqService().connection_status()
    assert connected and "Gemini fallback" in description
    assert len(state["calls"]) == 1 and state["calls"][0].method == "GET"
    state["status"] = 403
    assert not (await GroqService().connection_status())[0]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "method,payload",
    [
        ("generate_fixes", {"files": [], "skipped_issues": []}),
        (
            "verify_fixes",
            {"issues": [], "behavior_preserved": True, "unintended_changes": []},
        ),
    ],
)
async def test_fix_generation_and_validation_share_fallback(fallback, method, payload):
    state, _ = fallback
    state["text"] = json.dumps(payload)
    result = await getattr(GroqService(), method)({"files": []})
    assert result.model_dump() == payload
    assert (
        json.loads(state["calls"][0].content)["generationConfig"]["responseMimeType"]
        == "application/json"
    )


def test_review_graph_preserves_gemini_finding_source(
    fallback, client, ai_result, monkeypatch
):
    state, _ = fallback
    state["text"] = ai_result.model_dump_json()
    monkeypatch.setattr(
        "app.agents.review_agent.scan_code", AsyncMock(return_value=([], []))
    )
    response = client.post(
        "/api/review/code",
        json={"code": "def divide(a,b):\n    return a/b", "language": "python"},
    )
    assert (
        response.status_code == 200
        and response.json()["findings"][0]["source"] == "gemini"
    )
