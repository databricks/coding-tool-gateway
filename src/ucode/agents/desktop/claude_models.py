"""Model-name compatibility with Claude Desktop's gateway provider."""

import hashlib
import re

_ANTHROPIC_MARKERS = ("claude", "sonnet", "opus", "haiku", "fable", "mythos", "anthropic")
# Desktop 5.11492.5 checks this list before accepting Anthropic markers, including in aliases.
_REJECTED_MODEL = re.compile(
    r"ark-code|astron|command-r|deepseek|doubao|gemini|gemma|glm|gpt|grok|hermes|hy3|kimi|lfm|"
    r"\bling\b|llama|longcat|mimo|minimax|mistral|mixtral|moonshot|nemotron|openai|phi-|qianfan|"
    r"qwen|tc-code|\bunic\b|yi-|stepfun|step-3|seed-|bytedance|hunyuan|granite|amazon\.nova|"
    r"nova-|devstral|ministral|ernie|codex|arcee|trinity|abab|phi\d|\bk2\.|\bm2\.|jamba|"
    r"arctic|solar|mercury|zamba|kat-coder|\bds-|dpsk",
    re.ASCII,
)


def compatible_model_id(model_id: str) -> str | None:
    """Return a compatible ID; a new alias must also be advertised by the gateway."""
    name = model_id.lower()
    if _REJECTED_MODEL.search(name):
        return None
    if any(marker in name for marker in _ANTHROPIC_MARKERS):
        return model_id
    checksum = hashlib.sha256(model_id.encode("utf-8")).hexdigest()[:8]
    alias = f"anthropic-aigw-{checksum}-{model_id}"
    return None if _REJECTED_MODEL.search(alias.lower()) else alias
