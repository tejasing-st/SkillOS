"""LLM providers behind one tiny interface.

    provider.complete(system, prompt) -> Completion(text, input_tokens, output_tokens)

* anthropic - Claude via the official SDK (ANTHROPIC_API_KEY or `ant auth login`)
* openai    - OpenAI chat completions (OPENAI_API_KEY)
* mock      - deterministic, offline; fills each requested output with a placeholder.
              Lets the whole pipeline (plan -> execute -> validate -> trace) run without a key.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from typing import Protocol

DEFAULT_MODELS = {
    "anthropic": os.environ.get("SKILLOS_ANTHROPIC_MODEL", "claude-opus-5-6"),
    "openai": os.environ.get("SKILLOS_OPENAI_MODEL", "gpt-4o"),
    "mock": "mock-1",
}
PROVIDERS = ("auto", "anthropic", "openai", "mock")


class ProviderError(Exception):
    pass


@dataclass
class Completion:
    text: str
    input_tokens: int = 0
    output_tokens: int = 0
    model: str = ""


class Provider(Protocol):
    name: str
    model: str

    def complete(self, system: str, prompt: str) -> Completion: ...


class AnthropicProvider:
    name = "anthropic"

    def __init__(self, model: str | None = None, timeout: float = 600.0, effort: str | None = None):
        import anthropic

        self.model = model or DEFAULT_MODELS["anthropic"]
        self.effort = effort or os.environ.get("SKILLOS_EFFORT", "medium")
        self._anthropic = anthropic
        self._client = anthropic.Anthropic(timeout=timeout, max_retries=2)

    def complete(self, system: str, prompt: str) -> Completion:
        a = self._anthropic
        try:
            # Streaming avoids HTTP timeouts on long outputs; the SDK assembles the final message.
            # `fallbacks: "default"` re-runs a refused request on a suitable fallback model server-side.
            with self._client.beta.messages.stream(
                model=self.model,
                max_tokens=32000,
                system=system,
                messages=[{"role": "user", "content": prompt}],
                thinking={"type": "adaptive"},
                output_config={"effort": self.effort},
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            ) as stream:
                msg = stream.get_final_message()
        except a.AuthenticationError as e:
            raise ProviderError("Anthropic authentication failed: set ANTHROPIC_API_KEY or run `ant auth login`") from e
        except a.RateLimitError as e:
            raise ProviderError(f"Anthropic rate limit: {e}") from e
        except a.APIStatusError as e:
            raise ProviderError(f"Anthropic API error {e.status_code}: {e.message}") from e
        except a.APIConnectionError as e:
            raise ProviderError(f"cannot reach the Anthropic API: {e}") from e
        except TypeError as e:
            if "authentication" in str(e).lower():  # raised by the SDK when no credentials exist
                raise ProviderError(
                    "no Anthropic credentials found: run `ant auth login` or set ANTHROPIC_API_KEY"
                ) from e
            raise
        if msg.stop_reason == "refusal":
            raise ProviderError("the model declined this request (stop_reason=refusal)")
        text = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
        if msg.stop_reason == "max_tokens":
            text += "\n[truncated: max_tokens reached]"
        return Completion(text, msg.usage.input_tokens, msg.usage.output_tokens, msg.model)


class OpenAIProvider:
    name = "openai"

    def __init__(self, model: str | None = None, timeout: float = 600.0):
        import openai

        self.model = model or DEFAULT_MODELS["openai"]
        self._openai = openai
        self._client = openai.OpenAI(timeout=timeout, max_retries=2)

    def complete(self, system: str, prompt: str) -> Completion:
        o = self._openai
        try:
            resp = self._client.chat.completions.create(
                model=self.model,
                messages=[{"role": "system", "content": system}, {"role": "user", "content": prompt}],
            )
        except o.AuthenticationError as e:
            raise ProviderError("OpenAI authentication failed: set OPENAI_API_KEY") from e
        except o.APIError as e:
            raise ProviderError(f"OpenAI API error: {e}") from e
        choice = resp.choices[0]
        usage = resp.usage
        return Completion(
            choice.message.content or "",
            getattr(usage, "prompt_tokens", 0) or 0,
            getattr(usage, "completion_tokens", 0) or 0,
            resp.model,
        )


class MockProvider:
    """Deterministic offline provider. Reads the output contract embedded in the prompt."""

    name = "mock"

    def __init__(self, model: str | None = None, **_: object):
        self.model = model or DEFAULT_MODELS["mock"]

    def complete(self, system: str, prompt: str) -> Completion:
        contract = re.search(r"<output_contract>\s*(\{.*?\})\s*</output_contract>", prompt, re.S)
        if contract:
            spec = json.loads(contract.group(1))
            outputs = {}
            for o in spec.get("outputs", []):
                if o["type"] == "list":
                    outputs[o["name"]] = [f"[mock] {o['name']} item 1", f"[mock] {o['name']} item 2"]
                elif o["type"] == "object":
                    outputs[o["name"]] = {"mock": True, "note": f"placeholder {o['name']}"}
                else:
                    outputs[o["name"]] = (
                        f"## {o['name'].replace('_', ' ').title()}\n\n[mock] Placeholder for "
                        f"`{o['name']}` from skill `{spec.get('skill')}`. Run with --provider anthropic "
                        "or openai for a real result."
                    )
            text = json.dumps({"outputs": outputs})
        elif "<candidate_skills>" in prompt:
            names = re.findall(r'"name":\s*"([a-z0-9-]+)"', prompt)
            text = json.dumps({"skills": names[:2], "rationale": "[mock] top candidates"})
        else:
            text = "[mock] ok"
        return Completion(text, input_tokens=len(prompt) // 4, output_tokens=len(text) // 4, model=self.model)


def resolve_provider_name(name: str) -> str:
    if name != "auto":
        return name
    if os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN") or os.environ.get("ANTHROPIC_PROFILE"):
        return "anthropic"
    if os.path.isdir(os.path.expanduser("~/.config/anthropic")):
        return "anthropic"  # `ant auth login` profile
    if os.environ.get("OPENAI_API_KEY"):
        return "openai"
    return "mock"


def get_provider(name: str = "auto", model: str | None = None) -> Provider:
    resolved = resolve_provider_name(name)
    factories = {"anthropic": AnthropicProvider, "openai": OpenAIProvider, "mock": MockProvider}
    if resolved not in factories:
        raise ProviderError(f"unknown provider {name!r}; choose from {', '.join(PROVIDERS)}")
    try:
        return factories[resolved](model)
    except ProviderError:
        raise
    except Exception as e:  # e.g. the OpenAI client refuses to start without OPENAI_API_KEY
        hint = {"anthropic": "run `ant auth login` or set ANTHROPIC_API_KEY", "openai": "set OPENAI_API_KEY"}
        raise ProviderError(f"could not start the {resolved} provider ({e}); {hint.get(resolved, '')}") from e
