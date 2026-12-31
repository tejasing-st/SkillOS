from types import SimpleNamespace

import pytest

from skillos.runtime import providers
from skillos.runtime.providers import AnthropicProvider, ProviderError, get_provider, resolve_provider_name


class FakeStream:
    def __init__(self, msg, captured):
        self.msg, self.captured = msg, captured

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def get_final_message(self):
        return self.msg


def _fake_client(msg, captured):
    def stream(**kwargs):
        captured.update(kwargs)
        return FakeStream(msg, captured)

    return SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(stream=stream)))


def _msg(stop_reason="end_turn"):
    return SimpleNamespace(
        content=[SimpleNamespace(type="thinking", thinking=""), SimpleNamespace(type="text", text='{"outputs": {}}')],
        stop_reason=stop_reason,
        usage=SimpleNamespace(input_tokens=11, output_tokens=7),
        model="claude-opus-5-6",
    )


def test_anthropic_request_shape_and_parsing(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    p = AnthropicProvider()
    captured = {}
    p._client = _fake_client(_msg(), captured)
    c = p.complete("sys", "hello")
    assert c.text == '{"outputs": {}}' and (c.input_tokens, c.output_tokens) == (11, 7)
    assert captured["model"] == "claude-opus-5-6"
    assert captured["thinking"] == {"type": "adaptive"}
    assert captured["fallbacks"] == "default"
    assert captured["system"] == "sys"


def test_anthropic_refusal_raises(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    p = AnthropicProvider()
    p._client = _fake_client(_msg("refusal"), {})
    with pytest.raises(ProviderError, match="declined"):
        p.complete("sys", "hello")


def test_auto_provider_resolution(monkeypatch):
    monkeypatch.setattr(providers.os.path, "isdir", lambda p: False)
    assert resolve_provider_name("auto") == "mock"
    monkeypatch.setenv("OPENAI_API_KEY", "x")
    assert resolve_provider_name("auto") == "openai"
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    assert resolve_provider_name("auto") == "anthropic"
    with pytest.raises(ProviderError):
        get_provider("nope")
