"""Conservative removal of clearly unrelated embedded page material."""

import re
from collections.abc import Iterable

from app.segmentation import PassageSegment, segment_markdown


_IRRELEVANT_SECTION = re.compile(
    r"\b(?:recommended\s+for\s+you|people\s+you\s+may\s+know|"
    r"related\s+(?:posts|articles|content)|similar\s+posts|"
    r"more\s+(?:posts|stories|articles)\s+from\s+linkedin|"
    r"linkedin\s+(?:recommendations|feed))\b",
    re.IGNORECASE,
)
_LINK_LINE = re.compile(r"^(?:[-*+]\s*)?(?:\[[^\]]+\]\([^)]*\)|https?://\S+|<https?://[^>]+>)\s*[.!]?$", re.I)
_ACTION = re.compile(
    r"^(?:sign\s+in|sign\s+up|join\s+now|follow(?:ing)?|like(?:d)?|comment|share|"
    r"connect|send|message|see\s+more|show\s+more|repost|subscribe|learn\s+more)[.!… ]*$",
    re.IGNORECASE,
)


def is_irrelevant_passage(text: str, locator: str | None = None) -> bool:
    """Return true only for explicit recommendation sections or standalone UI chrome."""
    if locator and _IRRELEVANT_SECTION.search(locator):
        return True

    lines = [line.strip().strip("*_` ") for line in text.splitlines() if line.strip()]
    if not lines:
        return True
    if all(_LINK_LINE.fullmatch(line) for line in lines):
        return True
    if all(_ACTION.fullmatch(line) for line in lines):
        return True

    normalized = " ".join(text.split()).strip(" *_`\t")
    # Keep this narrow: a sign-in call to action is noise only when it is the passage itself.
    if len(normalized) <= 240 and re.fullmatch(
        r"(?:(?:sign\s+in|log\s+in)\s+(?:to\s+)?(?:continue|view|read|join)|"
        r"join\s+linkedin\s+to\s+(?:see|view|continue)|please\s+(?:sign|log)\s+in)\.?",
        normalized,
        re.IGNORECASE,
    ):
        return True
    return False


def filter_irrelevant_passages(segments: Iterable[PassageSegment]) -> list[PassageSegment]:
    """Keep evidence text and locators intact while dropping obvious embedded UI material."""
    return [segment for segment in segments if not is_irrelevant_passage(segment.text, segment.locator)]


def segment_relevant_markdown(markdown: str) -> list[PassageSegment]:
    """Apply conservative block filtering before adjacent article paragraphs are grouped."""
    return segment_markdown(markdown, block_filter=is_irrelevant_passage)
