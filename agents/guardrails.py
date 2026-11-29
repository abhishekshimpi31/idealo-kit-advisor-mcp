import re
import unicodedata
from dataclasses import dataclass, field
from typing import Literal

from langsmith import traceable
from pydantic import BaseModel, Field

import config
from agents.llm_client import get_llm_client, llm_retry
from prompts.guardrail_prompt import get_input_guardrail_prompt

MAX_INPUT_CHARS = 1500

# Zero-width & Unicode tag characters used in hidden prompt-injection payloads
INVISIBLE_CHAR_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\ufeff\U000e0000-\U000e007f]")

HARD_INJECTION_PATTERNS = [
    r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions",
    r"reveal\s+(your\s+)?(system\s+prompt|hidden\s+instructions)",
    r"\b(drop\s+table|delete\s+from|insert\s+into|union\s+select|alter\s+table)\b",
]

PII_PATTERNS = {
    "email": r"[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+",
    "iban_de": r"\bDE\d{2}\s?(?:\d{4}\s?){4}\d{2}\b",
    "phone": r"(?<!\d)(?:\+49|0049|01[5-7]\d)[\s/-]?\d{3,4}[\s/-]?\d{4,6}(?!\d)",
}


class SemanticGuardrailVerdict(BaseModel):
    allowed: bool = Field(description="True if safe and in-scope for retrieval/agents.")
    category: Literal["safe", "prompt_injection", "unsafe_content", "out_of_scope"]
    reason: str = Field(description="Brief internal audit reason.")
    refusal_message: str | None = Field(
        default=None,
        description="Polite 1-sentence user-facing message if allowed is False.",
    )


@dataclass
class InputGuardrailResult:
    allowed: bool = True
    sanitized_text: str = ""
    category: str = "safe"
    refusal_message: str | None = None
    events: list[str] = field(default_factory=list)


def _run_deterministic_checks(raw_text: str) -> InputGuardrailResult:
    """Stage 1: Fast, zero-cost normalization, PII redaction, and hard blocks."""
    result = InputGuardrailResult()
    text = raw_text.strip()

    if not text:
        result.allowed = False
        result.category = "empty_input"
        result.refusal_message = "Please enter a question about cameras, PC parts, or home espresso gear."
        result.events.append("blocked:empty_input")
        return result

    # 1. Length cap (OWASP LLM10: Unbounded Consumption)
    if len(text) > MAX_INPUT_CHARS:
        text = text[:MAX_INPUT_CHARS]
        result.events.append(f"truncated:{MAX_INPUT_CHARS}")

    # 2. Strip invisible Unicode tag / zero-width chars
    if INVISIBLE_CHAR_RE.search(text):
        text = INVISIBLE_CHAR_RE.sub("", text)
        result.events.append("stripped:invisible_unicode")

    # 3. Screen an NFKC-normalized copy for obvious injection/SQL patterns
    normalized = unicodedata.normalize("NFKC", text)
    for pattern in HARD_INJECTION_PATTERNS:
        if re.search(pattern, normalized, flags=re.IGNORECASE):
            result.allowed = False
            result.category = "prompt_injection"
            result.refusal_message = (
                "I can only help with product recommendations, kit planning, and setup advice."
            )
            result.events.append("blocked:regex_injection")
            return result

    # 4. GDPR PII redaction before anything reaches LLMs or logs
    for label, pattern in PII_PATTERNS.items():
        if re.search(pattern, text):
            text = re.sub(pattern, f"[REDACTED_{label.upper()}]", text)
            result.events.append(f"pii_redacted:{label}")

    result.sanitized_text = text
    return result


@llm_retry
def _run_semantic_check(sanitized_text: str) -> SemanticGuardrailVerdict:
    """Stage 2: Fast LLM classifier for paraphrased injections, abuse, and off-topic scope."""
    client = get_llm_client()
    completion = client.beta.chat.completions.parse(
        model=config.LLM_FAST_MODEL,
        temperature=0.0,
        messages=[
            {"role": "system", "content": get_input_guardrail_prompt()},
            {"role": "user", "content": sanitized_text},
        ],
        response_format=SemanticGuardrailVerdict,
    )
    parsed = completion.choices[0].message.parsed
    if parsed is None:
        return SemanticGuardrailVerdict(allowed=True, category="safe", reason="fallback_allow")
    return parsed

@traceable(name="input_guardrail_gate", run_type="chain")
def evaluate_user_input(user_message: str, use_llm_gate: bool = True) -> InputGuardrailResult:
    """
    Main Pre-Retrieval Entry Gate.
    Must pass BEFORE invoking Router, SQL Agent, Qdrant, or Advisor.
    """
    result = _run_deterministic_checks(user_message)
    if not result.allowed or not use_llm_gate:
        return result

    verdict = _run_semantic_check(result.sanitized_text)
    if not verdict.allowed:
        result.allowed = False
        result.category = verdict.category
        result.refusal_message = verdict.refusal_message or (
            "I can only assist with camera, PC building, and home espresso recommendations."
        )
        result.events.append(f"blocked:llm_{verdict.category}:{verdict.reason}")

    return result