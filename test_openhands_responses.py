import importlib
from types import SimpleNamespace

import pytest


@pytest.fixture
def sdk(monkeypatch):
    monkeypatch.setenv("LITELLM_LOCAL_MODEL_COST_MAP", "true")
    monkeypatch.setenv("LLM_MODEL", "nx-alink-gpt-6.1-sol")
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_BASE_URL", "https://gateway.example/v1")
    module = pytest.importorskip("openhands.sdk")
    monkeypatch.setattr(module.LLM, "uses_responses_api", module.LLM.uses_responses_api)
    return module


@pytest.mark.parametrize("module_name", [
    "openhands_utils",
    "app_framework_1.openhands_utils",
    "app_framework_2.openhands_utils",
    "app_modules_integration_1.openhands_utils",
    "app_modules_integration_2.openhands_utils",
    "api_sdk.openhands_utils",
])
def test_openhands_factories_force_responses_and_preserve_sdk_type(sdk, module_name):
    llm = importlib.import_module(module_name).build_openhands_llm()
    assert type(llm) is sdk.LLM
    assert llm.model == "openai/nx-alink-gpt-6.1-sol"
    assert llm.uses_responses_api()
    restored = sdk.LLM.model_validate(llm.model_dump(context={"expose_secrets": True}))
    assert restored.uses_responses_api()
    assert llm.resolve_diff_from_deserialized(restored).uses_responses_api()
    agent = sdk.Agent(llm=llm, include_default_tools=[], tools=[])
    assert any(item is llm for item in agent.get_all_llms())


def test_responses_sends_tools_and_reasoning_to_responses_transport(sdk, monkeypatch):
    from app_modules_integration_2.openhands_utils import build_openhands_llm
    from litellm.types.llms.openai import ResponsesAPIResponse

    transport = importlib.import_module("openhands.sdk.llm.llm")
    requests = []

    def responses(**kwargs):
        requests.append(kwargs)
        return ResponsesAPIResponse(
            id="resp_test", created_at=0, model=kwargs["model"], status="completed",
            output=[{
                "type": "message", "id": "msg_test", "role": "assistant", "status": "completed",
                "content": [{"type": "output_text", "text": "OK", "annotations": []}],
            }],
        )

    def completion(**kwargs):
        pytest.fail("Unexpected Chat Completions request")

    monkeypatch.setattr(transport, "litellm_responses", responses)
    monkeypatch.setattr(transport, "litellm_completion", completion)
    tool = {"type": "function", "name": "inspect_project", "description": "Inspect the project",
            "parameters": {"type": "object", "properties": {}}}
    llm = build_openhands_llm()
    llm.responses(
        messages=[sdk.Message(role="user", content=[sdk.TextContent(text="Inspect the project")])],
        tools=[SimpleNamespace(to_responses_tool=lambda **kwargs: tool)], store=False,
    )
    request, = requests
    assert request["tools"] == [tool]
    assert request["reasoning"] == {"effort": "high"}
    assert request["api_base"] == "https://gateway.example/v1"
    assert request["model"] == "openai/nx-alink-gpt-6.1-sol"
