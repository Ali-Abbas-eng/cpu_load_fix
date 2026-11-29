"""Provider-neutral chat with tool calling.

Each adapter keeps the conversation in its provider's native format (so e.g. Claude's thinking
blocks are passed back unchanged) and exposes the same three calls:
    send_user(text) -> Turn
    send_tool_results([ToolResult]) -> Turn
    list_models() -> [str]
"""
import json
import uuid
from dataclasses import dataclass, field

from . import providers

# Models that accept the server-side refusal fallback (beta). Other Claude models are sent without it.
_FALLBACK_MODELS = {"claude-fable-5-2", "claude-fable-5-1", "claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5"}


class LlmError(Exception):
    def __init__(self, message, retryable=False):
        super().__init__(message)
        self.retryable = retryable


@dataclass
class ToolCall:
    id: str
    name: str
    args: dict
    error: str = None      # set when the model produced arguments that are not valid JSON


@dataclass
class ToolResult:
    id: str
    content: str
    is_error: bool = False


@dataclass
class Turn:
    text: str
    calls: list = field(default_factory=list)
    stop: str = None
    input_tokens: int = 0
    output_tokens: int = 0


def make_chat(cfg: dict, key: str, system: str, tools: list):
    prov = providers.get(cfg.get("provider")) or {}
    if prov.get("kind") == "anthropic":
        return AnthropicChat(cfg, prov, key, system, tools)
    return OpenAIChat(cfg, prov, key, system, tools)


def list_models(cfg: dict, key: str):
    return make_chat(cfg, key, "", []).list_models()


# --------------------------------------------------------------------------------------- Anthropic

class AnthropicChat:
    def __init__(self, cfg, prov, key, system, tools):
        try:
            import anthropic
        except ImportError:
            raise LlmError("The 'anthropic' package is not installed (pip install anthropic).")
        self.anthropic = anthropic
        kw = {"api_key": key or "none", "max_retries": 3, "timeout": 600.0}
        base = cfg.get("base_url") or prov.get("base_url")
        if base:
            kw["base_url"] = base
        self.client = anthropic.Anthropic(**kw)
        self.model = cfg.get("model") or prov.get("default_model") or "claude-opus-5-5"
        self.effort = cfg.get("effort") or "high"
        self.system = [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}] if system else None
        self.tools = [{"name": t["name"], "description": t["description"], "input_schema": t["parameters"]} for t in tools]
        self.messages = []
        self.use_thinking = True
        self.use_fallbacks = self.model in _FALLBACK_MODELS and not cfg.get("base_url")

    def send_user(self, text):
        self.messages.append({"role": "user", "content": text})
        return self._call()

    def send_tool_results(self, results):
        self.messages.append({"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": r.id, "content": r.content, "is_error": r.is_error} for r in results]})
        return self._call()

    def _call(self):
        a = self.anthropic
        while True:
            kw = {"model": self.model, "max_tokens": 16000, "messages": self.messages}
            if self.system:
                kw["system"] = self.system
            if self.tools:
                kw["tools"] = self.tools
            if self.use_thinking:
                kw["thinking"] = {"type": "adaptive"}
                kw["output_config"] = {"effort": self.effort}
            try:
                if self.use_fallbacks:
                    resp = self.client.beta.messages.create(betas=["server-side-fallback-2026-07-01"], fallbacks="default", **kw)
                else:
                    resp = self.client.messages.create(**kw)
            except a.BadRequestError as e:
                msg = str(e).lower()
                first = not any(m["role"] == "assistant" for m in self.messages)
                if self.use_fallbacks and first and "fallback" in msg:
                    self.use_fallbacks = False
                    continue
                if self.use_thinking and first and any(w in msg for w in ("thinking", "effort", "output_config")):
                    self.use_thinking = False       # older model: retry without adaptive thinking / effort
                    continue
                raise LlmError(f"Request rejected: {e}")
            except a.AuthenticationError:
                raise LlmError("The API key was rejected (authentication error).")
            except a.PermissionDeniedError:
                raise LlmError("This API key has no access to that model or feature.")
            except a.NotFoundError:
                raise LlmError(f"Model '{self.model}' was not found.")
            except a.RateLimitError:
                raise LlmError("Rate limited by the provider - will retry later.", retryable=True)
            except a.APIStatusError as e:
                raise LlmError(f"Provider error {e.status_code}: {e.message}", retryable=e.status_code >= 500)
            except a.APIConnectionError:
                raise LlmError("Could not reach the provider (network error).", retryable=True)

            self.messages.append({"role": "assistant", "content": resp.content})
            if resp.stop_reason == "pause_turn":
                continue
            text = "".join(b.text for b in resp.content if b.type == "text")
            calls = [ToolCall(b.id, b.name, dict(b.input or {})) for b in resp.content if b.type == "tool_use"]
            if resp.stop_reason == "refusal":
                details = getattr(resp, "stop_details", None)
                text = (text + "\n\n" if text else "") + "[The model declined this request" + (
                    f": {details.explanation}" if details is not None and getattr(details, "explanation", None) else "") + "]"
            u = resp.usage
            return Turn(text, calls, resp.stop_reason, u.input_tokens + (u.cache_read_input_tokens or 0), u.output_tokens)

    def list_models(self):
        try:
            return sorted((m.id for m in self.client.models.list()), reverse=True)
        except self.anthropic.AuthenticationError:
            raise LlmError("The API key was rejected (authentication error).")
        except self.anthropic.APIConnectionError:
            raise LlmError("Could not reach the provider (network error).")
        except self.anthropic.APIStatusError as e:
            raise LlmError(f"Provider error {e.status_code}: {e.message}")


# --------------------------------------------------------------------------------------- OpenAI-compatible

class OpenAIChat:
    def __init__(self, cfg, prov, key, system, tools):
        try:
            import openai
        except ImportError:
            raise LlmError("The 'openai' package is not installed (pip install openai).")
        self.openai = openai
        base = cfg.get("base_url") or prov.get("base_url")
        if not base:
            raise LlmError("This provider needs an endpoint URL.")
        self.client = openai.OpenAI(api_key=key or "not-needed", base_url=base, default_headers=prov.get("headers"),
                                    max_retries=3, timeout=600.0)
        self.model = cfg.get("model")
        self.messages = [{"role": "system", "content": system}] if system else []
        self.tools = [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                                        "parameters": t["parameters"]}} for t in tools]

    def send_user(self, text):
        self.messages.append({"role": "user", "content": text})
        return self._call()

    def send_tool_results(self, results):
        for r in results:
            self.messages.append({"role": "tool", "tool_call_id": r.id,
                                  "content": ("ERROR: " if r.is_error else "") + r.content})
        return self._call()

    def _call(self):
        o = self.openai
        if not self.model:
            raise LlmError("No model selected.")
        kw = {"model": self.model, "messages": self.messages}
        if self.tools:
            kw["tools"] = self.tools
            kw["tool_choice"] = "auto"
        try:
            resp = self.client.chat.completions.create(**kw)
        except o.AuthenticationError:
            raise LlmError("The API key was rejected (authentication error).")
        except o.PermissionDeniedError:
            raise LlmError("This API key has no access to that model.")
        except o.NotFoundError:
            raise LlmError(f"Model '{self.model}' or the endpoint was not found.")
        except o.RateLimitError:
            raise LlmError("Rate limited by the provider - will retry later.", retryable=True)
        except o.BadRequestError as e:
            raise LlmError(f"Request rejected: {e}")
        except o.APIStatusError as e:
            raise LlmError(f"Provider error {e.status_code}: {e.message}", retryable=e.status_code >= 500)
        except o.APIConnectionError:
            raise LlmError("Could not reach the provider (network error).", retryable=True)
        if not resp.choices:
            raise LlmError("The provider returned no answer.")
        choice = resp.choices[0]
        msg = choice.message
        entry = {"role": "assistant", "content": msg.content or ""}
        calls = []
        for tc in (msg.tool_calls or []):
            tid = tc.id or ("call_" + uuid.uuid4().hex[:12])
            raw = tc.function.arguments or "{}"
            try:
                args, err = json.loads(raw), None
                if not isinstance(args, dict):
                    args, err = {}, "arguments must be a JSON object"
            except ValueError as e:
                args, err = {}, f"invalid JSON arguments: {e}"
            calls.append(ToolCall(tid, tc.function.name, args, err))
        if calls:
            entry["tool_calls"] = [{"id": c.id, "type": "function",
                                    "function": {"name": c.name, "arguments": json.dumps(c.args)}} for c in calls]
        self.messages.append(entry)
        u = resp.usage
        return Turn(msg.content or "", calls, choice.finish_reason,
                    getattr(u, "prompt_tokens", 0) or 0, getattr(u, "completion_tokens", 0) or 0)

    def list_models(self):
        try:
            return sorted(m.id for m in self.client.models.list())
        except self.openai.AuthenticationError:
            raise LlmError("The API key was rejected (authentication error).")
        except self.openai.APIConnectionError:
            raise LlmError("Could not reach the provider (network error).")
        except self.openai.APIStatusError as e:
            raise LlmError(f"Provider error {e.status_code}: {e.message}")
