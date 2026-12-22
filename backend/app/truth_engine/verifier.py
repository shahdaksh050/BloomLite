"""HARD Numerical Isolation & Zero-Hallucination ClaimVerifier firewall."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.core.security import sha256_hex
from app.schemas.truth import CitationSpan

# Extract numbers including optional sign, commas, decimals, and %
NUMBER_RE = re.compile(r"[+\-−]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[eE][+-]?\d+)?%?")

BANNED_HYPE_PHRASES = (
    "guaranteed",
    "100% certain",
    "definitely will",
    "cannot fail",
    "risk-free profit",
    "sure shot",
)


@dataclass
class VerificationResult:
    passed: bool
    ungrounded_numbers: list[str] = field(default_factory=list)
    bad_citations: list[str] = field(default_factory=list)
    banned_phrases: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _norm_num(token: str) -> str:
    value = token.strip().lstrip("+").replace(",", "").replace("−", "-")
    suffix = "%" if value.endswith("%") else ""
    value = value.removesuffix("%")
    if "." in value and "e" not in value.lower():
        value = value.rstrip("0").rstrip(".")
    return value + suffix


def _extract_numbers(text: str) -> list[str]:
    return [m.group(0) for m in NUMBER_RE.finditer(text or "")]


def verify_citations(raw_text: str, raw_sha256: str, citations: list[CitationSpan]) -> list[str]:
    if raw_sha256 != sha256_hex(raw_text):
        return ["source digest mismatch"]
    if not citations:
        return ["missing citation"]
    bad: list[str] = []
    for i, c in enumerate(citations):
        if c.raw_sha256 != raw_sha256:
            bad.append(f"citation[{i}]: sha256 mismatch")
            continue
        if c.end_char > len(raw_text) or c.start_char >= c.end_char:
            bad.append(f"citation[{i}]: out-of-bounds span [{c.start_char}:{c.end_char}]")
            continue
        sliced = raw_text[c.start_char : c.end_char]
        if not sliced.strip() or sliced != c.quote:
            bad.append(f"citation[{i}]: quote does not match raw text verbatim")
    return bad


def verify_summary_against_facts(
    *,
    generated_text: str,
    raw_text: str,
    raw_sha256: str,
    fact_numbers: list[str | int | float],
    citations: list[CitationSpan],
) -> VerificationResult:
    """Reject any generated text containing fabricated numbers, bad citations, or hype language."""
    allowed = {_norm_num(str(value)) for value in fact_numbers}
    for citation in citations:
        allowed.update(_norm_num(tok) for tok in _extract_numbers(citation.quote))
    ungrounded = [tok for tok in _extract_numbers(generated_text) if _norm_num(tok) not in allowed]

    bad_citations = verify_citations(raw_text, raw_sha256, citations)

    lower = generated_text.lower()
    banned = [p for p in BANNED_HYPE_PHRASES if p in lower]

    notes: list[str] = []
    if ungrounded:
        notes.append(f"Ungrounded numbers rejected: {', '.join(ungrounded[:6])}")
    if bad_citations:
        notes.append(f"Invalid citations: {', '.join(bad_citations[:4])}")
    if banned:
        notes.append(f"Banned certainty hype removed: {', '.join(banned)}")

    passed = bool(generated_text.strip()) and not ungrounded and not bad_citations and not banned
    return VerificationResult(
        passed=passed,
        ungrounded_numbers=ungrounded,
        bad_citations=bad_citations,
        banned_phrases=banned,
        notes=notes,
    )
