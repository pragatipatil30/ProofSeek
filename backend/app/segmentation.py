from collections.abc import Callable
from dataclasses import dataclass
import re


@dataclass(frozen=True)
class PassageSegment:
    index: int
    text: str
    locator: str | None


@dataclass(frozen=True)
class _Block:
    text: str
    locator: str | None
    link_only: bool


_HEADING = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$")
_LINK_ONLY = re.compile(r"^(?:[-*+]\s+)?(?:\[[^\]]+\]\([^)]*\)|<https?://[^>]+>|https?://\S+)[ \t]*$")
_SENTENCE_BOUNDARY = re.compile(r"(?<=[.!?])(?=\s)")


def _is_link_only(text: str) -> bool:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return len(lines) >= 2 and all(_LINK_ONLY.fullmatch(line) for line in lines)


def _parse_blocks(markdown: str) -> list[_Block]:
    lines = markdown.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    headings: list[tuple[int, str]] = []
    blocks: list[_Block] = []
    current: list[str] = []
    in_fence = False
    fence_marker = ""

    def flush() -> None:
        nonlocal current
        text = "\n".join(current).strip()
        current = []
        if text:
            locator = " > ".join(title for _, title in headings) or None
            blocks.append(_Block(text=text, locator=locator, link_only=_is_link_only(text)))

    for line in lines:
        fence = re.match(r"^\s*(```+|~~~+)", line)
        if fence:
            marker = fence.group(1)[:3]
            if not in_fence:
                in_fence = True
                fence_marker = marker
            elif marker == fence_marker:
                in_fence = False
            current.append(line)
            continue

        if not in_fence:
            heading = _HEADING.match(line)
            if heading:
                flush()
                level = len(heading.group(1))
                title = heading.group(2).strip()
                headings = [(prior_level, prior_title) for prior_level, prior_title in headings if prior_level < level]
                headings.append((level, title))
                continue
            setext = re.match(r"^ {0,3}(=+|-+)[ \t]*$", line)
            if setext and current:
                title = " ".join(part.strip() for part in current if part.strip())
                current = []
                level = 1 if setext.group(1).startswith("=") else 2
                headings = [(prior_level, prior_title) for prior_level, prior_title in headings if prior_level < level]
                headings.append((level, title))
                continue
            if not line.strip():
                flush()
                continue
        current.append(line)
    flush()

    # Drop only link-only blocks at the document edges, where navigation is most likely.
    content_indexes = [index for index, block in enumerate(blocks) if not block.link_only]
    first_content = content_indexes[0] if content_indexes else len(blocks)
    last_content = content_indexes[-1] if content_indexes else -1
    blocks = [
        block for index, block in enumerate(blocks)
        if not (block.link_only and (index < first_content or index > last_content))
    ]

    # Exact repeated blocks under the same actual heading are safe duplicates to collapse.
    unique_blocks: list[_Block] = []
    seen: set[tuple[str | None, str]] = set()
    for block in blocks:
        normalized = " ".join(block.text.split())
        key = (block.locator, normalized)
        if key in seen:
            continue
        seen.add(key)
        unique_blocks.append(block)
    return unique_blocks


def _split_oversized(text: str, max_chars: int) -> list[str]:
    if len(text) <= max_chars:
        return [text]
    pieces = _SENTENCE_BOUNDARY.split(text)
    chunks: list[str] = []
    current = ""
    for piece in pieces:
        if len(piece) <= max_chars:
            if current and len(current) + len(piece) > max_chars:
                chunks.append(current.strip())
                current = piece
            else:
                current += piece
            continue

        if current.strip():
            chunks.append(current.strip())
            current = ""
        remainder = piece
        while len(remainder) > max_chars:
            cut = remainder.rfind(" ", 0, max_chars + 1)
            if cut <= 0:
                cut = max_chars
            chunks.append(remainder[:cut].strip())
            remainder = remainder[cut:].strip()
        current = remainder
    if current.strip():
        chunks.append(current.strip())
    return chunks


def segment_markdown(
    markdown: str,
    *,
    max_chars: int = 1800,
    block_filter: Callable[[str, str | None], bool] | None = None,
) -> list[PassageSegment]:
    """Split Markdown into deterministic passages without discarding body text."""
    if max_chars < 1:
        raise ValueError("max_chars must be positive")
    blocks = _parse_blocks(markdown)
    if block_filter is not None:
        blocks = [block for block in blocks if not block_filter(block.text, block.locator)]
    grouped: list[tuple[str | None, str]] = []
    current_locator: str | None = None
    current_text = ""

    def flush() -> None:
        nonlocal current_text
        if current_text.strip():
            grouped.append((current_locator, current_text.strip()))
        current_text = ""

    for block in blocks:
        pieces = _split_oversized(block.text, max_chars)
        for piece in pieces:
            if current_text and (block.locator != current_locator or len(current_text) + 2 + len(piece) > max_chars):
                flush()
            if not current_text:
                current_locator = block.locator
                current_text = piece
            else:
                current_text = f"{current_text}\n\n{piece}"
    flush()

    return [PassageSegment(index=index, text=text, locator=locator) for index, (locator, text) in enumerate(grouped, start=1)]
