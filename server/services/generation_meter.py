"""Keep usage provenance separate from the platform credit decision."""

from dataclasses import dataclass
from typing import Any, Literal

from memory.tokenizer import tokenizer
from services.prose_length import count_generated_words


@dataclass
class StreamAttempts:
    count: int = 0


@dataclass(frozen=True)
class GenerationUsage:
    prompt_tokens: int
    cached_tokens: int
    completion_tokens: int
    source: Literal["reported", "estimated", "unknown"]
    attempts: int
    output_limit: int | None
    target_words: int | None = None
    generated_words: int = 0

    @property
    def detail(self) -> dict[str, Any]:
        # Never store the response object, provider error, credentials or text.
        return {
            "usage_source": self.source,
            "target_words": self.target_words,
            "generated_words": self.generated_words,
            "output_limit": self.output_limit,
            "over_output_limit": (
                self.source == "reported" and self.output_limit is not None
                and self.completion_tokens > self.output_limit
            ),
        }


def measure_generation(package: Any, usage: dict, generated_text: str) -> GenerationUsage:
    """Estimate only new output, excluding a saved prefix from a resumed call."""
    def tokens(value: Any) -> int | None:
        return value if type(value) is int and 0 <= value <= 2_147_483_647 else None

    prompt = tokens(usage.get("prompt_tokens"))
    completion = tokens(usage.get("completion_tokens"))
    details = usage.get("prompt_tokens_details")
    cached = tokens(details.get("cached_tokens")) if isinstance(details, dict) else None
    source = "reported"
    if prompt is None or completion is None:
        source = "estimated" if generated_text or prompt is not None or completion is not None else "unknown"
    if prompt is None:
        prompt = package.prompt_tokens if source != "unknown" else 0
    if completion is None:
        completion = tokenizer.count(generated_text) if generated_text else 0
    policy = getattr(getattr(package, "context", None), "policy", None)
    return GenerationUsage(
        prompt_tokens=prompt,
        cached_tokens=min(cached or 0, prompt),
        completion_tokens=completion,
        source=source,
        attempts=max(1, getattr(getattr(package, "attempts", None), "count", 0)),
        output_limit=getattr(policy, "reserved_output_tokens", None),
        target_words=getattr(package, "target_words", None),
        generated_words=count_generated_words(generated_text),
    )
