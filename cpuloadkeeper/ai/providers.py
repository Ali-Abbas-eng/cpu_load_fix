"""Supported AI providers.

Two wire protocols cover all of them:
  * "anthropic" - Anthropic Messages API via the official `anthropic` SDK
  * "openai"    - the OpenAI Chat Completions protocol via the official `openai` SDK, which almost every
                  other provider (and local servers such as Ollama / LM Studio) also speaks.

Model lists change often, so apart from Anthropic's current models the dashboard fetches the
provider's live model list (`/models`) instead of relying on hard-coded names.
"""

PROVIDERS = [
    {"id": "anthropic", "name": "Anthropic (Claude)", "kind": "anthropic", "group": "cloud",
     "base_url": "", "key_url": "https://console.anthropic.com/settings/keys",
     "models": ["claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5", "claude-fable-5-2"],
     "default_model": "claude-opus-5-5"},
    {"id": "openai", "name": "OpenAI", "kind": "openai", "group": "cloud",
     "base_url": "https://api.openai.com/v1", "key_url": "https://platform.openai.com/api-keys"},
    {"id": "google", "name": "Google Gemini", "kind": "openai", "group": "cloud",
     "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/", "key_url": "https://aistudio.google.com/apikey"},
    {"id": "azure", "name": "Azure OpenAI / Azure AI Foundry", "kind": "openai", "group": "cloud",
     "base_url": "", "base_url_required": True,
     "base_url_hint": "https://YOUR-RESOURCE.openai.azure.com/openai/v1/",
     "model_hint": "your deployment name", "key_url": "https://portal.azure.com/"},
    {"id": "mistral", "name": "Mistral AI", "kind": "openai", "group": "cloud",
     "base_url": "https://api.mistral.ai/v1", "key_url": "https://console.mistral.ai/api-keys"},
    {"id": "xai", "name": "xAI (Grok)", "kind": "openai", "group": "cloud",
     "base_url": "https://api.x.ai/v1", "key_url": "https://console.x.ai/"},
    {"id": "deepseek", "name": "DeepSeek", "kind": "openai", "group": "cloud",
     "base_url": "https://api.deepseek.com/v1", "key_url": "https://platform.deepseek.com/api_keys"},
    {"id": "groq", "name": "Groq", "kind": "openai", "group": "cloud",
     "base_url": "https://api.groq.com/openai/v1", "key_url": "https://console.groq.com/keys"},
    {"id": "openrouter", "name": "OpenRouter (hundreds of models)", "kind": "openai", "group": "cloud",
     "base_url": "https://openrouter.ai/api/v1", "key_url": "https://openrouter.ai/keys",
     "headers": {"HTTP-Referer": "https://github.com/Ali-Abbas-eng/cpu_load_fix", "X-Title": "CPU Load Keeper"}},
    {"id": "together", "name": "Together AI", "kind": "openai", "group": "cloud",
     "base_url": "https://api.together.xyz/v1", "key_url": "https://api.together.ai/settings/api-keys"},
    {"id": "fireworks", "name": "Fireworks AI", "kind": "openai", "group": "cloud",
     "base_url": "https://api.fireworks.ai/inference/v1", "key_url": "https://fireworks.ai/account/api-keys"},
    {"id": "cerebras", "name": "Cerebras", "kind": "openai", "group": "cloud",
     "base_url": "https://api.cerebras.ai/v1", "key_url": "https://cloud.cerebras.ai/"},
    {"id": "cohere", "name": "Cohere", "kind": "openai", "group": "cloud",
     "base_url": "https://api.cohere.ai/compatibility/v1", "key_url": "https://dashboard.cohere.com/api-keys"},
    {"id": "qwen", "name": "Alibaba Qwen (DashScope)", "kind": "openai", "group": "cloud",
     "base_url": "https://dashscope-intl.aliyuncs.com/compatible-mode/v1", "key_url": "https://modelstudio.console.alibabacloud.com/"},
    {"id": "moonshot", "name": "Moonshot AI (Kimi)", "kind": "openai", "group": "cloud",
     "base_url": "https://api.moonshot.ai/v1", "key_url": "https://platform.moonshot.ai/"},
    {"id": "nvidia", "name": "NVIDIA NIM", "kind": "openai", "group": "cloud",
     "base_url": "https://integrate.api.nvidia.com/v1", "key_url": "https://build.nvidia.com/"},
    {"id": "huggingface", "name": "Hugging Face Inference", "kind": "openai", "group": "cloud",
     "base_url": "https://router.huggingface.co/v1", "key_url": "https://huggingface.co/settings/tokens"},
    {"id": "github", "name": "GitHub Models", "kind": "openai", "group": "cloud",
     "base_url": "https://models.github.ai/inference", "key_url": "https://github.com/settings/tokens"},
    {"id": "ollama", "name": "Ollama (local)", "kind": "openai", "group": "local",
     "base_url": "http://localhost:11434/v1", "key_required": False},
    {"id": "lmstudio", "name": "LM Studio (local)", "kind": "openai", "group": "local",
     "base_url": "http://localhost:1234/v1", "key_required": False},
    {"id": "custom", "name": "Other OpenAI-compatible endpoint", "kind": "openai", "group": "custom",
     "base_url": "", "base_url_required": True, "base_url_hint": "https://host/v1", "key_required": False},
    {"id": "custom_anthropic", "name": "Other Anthropic-compatible endpoint", "kind": "anthropic", "group": "custom",
     "base_url": "", "base_url_required": True, "base_url_hint": "https://host", "key_required": False},
]

BY_ID = {p["id"]: p for p in PROVIDERS}


def get(pid):
    return BY_ID.get(pid)


def public_list():
    out = []
    for p in PROVIDERS:
        d = dict(p)
        d.setdefault("key_required", True)
        d.setdefault("models", [])
        d.pop("headers", None)
        out.append(d)
    return out
