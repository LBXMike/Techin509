"""Which model answers (API, local Ollama, offline), and Ollama's error messages.

No network: the OpenAI client is replaced by a fake that records the request.
"""

import sys
from types import SimpleNamespace

import pytest

import ProjectMain.agent as agent
from ProjectMain.agent import backend_name, default_chat, ollama_chat
from ProjectMain.chatbot import model_error_message

MESSAGES = [{"role": "system", "content": "S"}, {"role": "user", "content": "How much was milk?"}]
TOOLS = [{"name": "search_documents", "description": "Search",
          "input_schema": {"type": "object", "properties": {"query": {"type": "string"}}}}]


@pytest.fixture
def use_ollama(monkeypatch):
    monkeypatch.setenv("RIBOT_LLM", "ollama")
    monkeypatch.setenv("OLLAMA_MODEL", "qwen2.5:3b")
    monkeypatch.setenv("OLLAMA_HOST", "http://localhost:11434")


def record(name, calls):
    def fake(messages, tools):
        calls.append(name)
        return {"role": "assistant", "content": [{"type": "text", "text": name}]}
    return fake


# --- Routing ---------------------------------------------------------------------------

def test_ollama_wins_even_when_a_key_is_set(monkeypatch, use_ollama):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    calls = []
    monkeypatch.setattr(agent, "ollama_chat", record("ollama", calls))
    monkeypatch.setattr(agent, "chat_tools", record("api", calls))
    default_chat(MESSAGES, TOOLS)
    assert calls == ["ollama"]


def test_key_without_ollama_uses_the_api(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    calls = []
    monkeypatch.setattr(agent, "chat_tools", record("api", calls))
    default_chat(MESSAGES, TOOLS)
    assert calls == ["api"]


def test_no_key_and_no_ollama_is_offline():
    reply = default_chat(MESSAGES, TOOLS)  # conftest blanks the key
    assert reply["content"][0]["type"] == "tool_use"  # the scripted fake searches first


@pytest.mark.parametrize("env, expected", [
    ({"RIBOT_LLM": "ollama", "OLLAMA_MODEL": "qwen2.5:3b"}, "local Ollama model qwen2.5:3b"),
    ({"OPENAI_API_KEY": "sk-test", "CHAT_MODEL": "openai/gpt-4o-mini"}, "API model openai/gpt-4o-mini"),
    ({}, "offline scripted model"),
])
def test_backend_name(monkeypatch, env, expected):
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    assert backend_name().startswith(expected)


# --- The Ollama request ------------------------------------------------------------------

class FakeOpenAI:
    """Stands in for openai.OpenAI; records the request, returns a tool call."""

    last = None

    def __init__(self, base_url, api_key):
        FakeOpenAI.last = {"base_url": base_url, "api_key": api_key}
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, **request):
        FakeOpenAI.last["request"] = request
        call = SimpleNamespace(id="call_1", function=SimpleNamespace(
            name="search_documents", arguments='{"query": "milk"}'))
        message = SimpleNamespace(tool_calls=[call], content=None)
        return SimpleNamespace(choices=[SimpleNamespace(message=message)])


def test_ollama_request_uses_the_local_endpoint_and_tools(monkeypatch, use_ollama):
    # A stand-in `openai` module, so this works even where openai isn't installed.
    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(OpenAI=FakeOpenAI))
    reply = ollama_chat(MESSAGES, TOOLS)
    sent = FakeOpenAI.last
    assert sent["base_url"] == "http://localhost:11434/v1"
    assert sent["request"]["model"] == "qwen2.5:3b"
    assert sent["request"]["tools"][0]["function"]["name"] == "search_documents"
    assert sent["request"]["tools"][0]["function"]["parameters"] == TOOLS[0]["input_schema"]
    # The reply comes back in the same block shape the agent loop reads.
    assert reply["content"][0] == {"type": "tool_use", "id": "call_1",
                                   "name": "search_documents", "input": {"query": "milk"}}


# --- Ollama errors in plain language ----------------------------------------------------

class APIConnectionError(Exception):
    """Same class name as openai's, which is what the message check looks at."""


class StatusError(Exception):
    def __init__(self, status_code, text):
        super().__init__(text)
        self.status_code = status_code


@pytest.mark.parametrize("error, expected", [
    (APIConnectionError("Connection error."), "Can't reach Ollama at http://localhost:11434"),
    (StatusError(404, "model 'qwen2.5:3b' not found"), "Run: ollama pull qwen2.5:3b"),
    (StatusError(400, "registry.ollama.ai/library/gemma3:1b does not support tools"),
     "can't use tools"),
])
def test_ollama_errors_say_what_to_do(use_ollama, error, expected):
    assert expected in model_error_message(error)
