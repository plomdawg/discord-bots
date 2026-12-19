"""Split a markdown answer into Discord-sized (<=2000 char) message chunks.

Tries to break on paragraph / line boundaries, and re-opens code fences across a
split so a fenced block never ends up half-open in one message and orphaned in the
next. A single line longer than the limit is hard-split; when it sits inside a
fenced block, every fragment carries its own open+close fence so no fragment is
ever a bare line of code with no context.
"""

DISCORD_LIMIT = 2000


def _hard_split(text: str, limit: int) -> list[str]:
    return [text[i : i + limit] for i in range(0, len(text), limit)]


def chunk(text: str, limit: int = DISCORD_LIMIT) -> list[str]:
    text = (text or "").strip()
    if not text:
        return []
    if len(text) <= limit:
        return [text]

    # Reserve room for a possible re-opened fence line ("```lang\n").
    budget = limit - 12
    chunks: list[str] = []
    current = ""
    open_fence: str | None = None  # the fence token+lang currently open, e.g. "```py"
    fence_at = 0  # index in `current` where the open fence line starts
    fence_content = False  # `current` holds content beyond the (re-opened) fence

    def flush() -> None:
        nonlocal current, fence_at, fence_content
        if current.strip():
            chunks.append(current.rstrip("\n"))
        current = ""
        fence_at = 0
        fence_content = False

    for line in text.split("\n"):
        # Track fenced code blocks so we can carry them across chunk boundaries.
        stripped = line.lstrip()
        is_fence = stripped.startswith("```")

        candidate = line if not current else current + "\n" + line
        prefix = (open_fence + "\n") if open_fence else ""

        if len(prefix) + len(candidate) > budget:
            if open_fence:
                if fence_content:
                    current += "\n```"  # close the open fence in this chunk
                else:
                    # Fence with no content yet: drop it, keep any pre-fence text.
                    current = current[:fence_at].rstrip("\n")
            flush()
            current = (open_fence + "\n" + line) if open_fence else line
            fence_at = 0
            fence_content = bool(line.strip()) and open_fence is not None and not is_fence
            # A single oversized line: hard-split it.
            if len(current) > budget:
                fence_prefix = (open_fence + "\n") if open_fence else ""
                piece_budget = budget - len(fence_prefix) - 4  # -4 for "\n```"
                if open_fence and piece_budget > 0:
                    # Every fragment is a self-contained fenced block.
                    for piece in _hard_split(line, piece_budget):
                        chunks.append(fence_prefix + piece + "\n```")
                    current = fence_prefix  # next line re-opens naturally
                    fence_content = False
                else:
                    # Pathological fence line (>= ~1983 chars): no room for content
                    # inside a fence, so fall back to the plain hard split.
                    for piece in _hard_split(current, budget):
                        chunks.append(piece)
                    current = ""
                    fence_content = False
        else:
            current = candidate
            if open_fence and not is_fence and line.strip():
                fence_content = True

        if is_fence:
            if open_fence:
                # Closing fence: if the block never held content, drop the whole
                # pair instead of emitting an empty ```lang\n``` chunk.
                if not fence_content:
                    current = current[:fence_at].rstrip("\n")
                open_fence = None
                fence_content = False
            else:
                open_fence = stripped.rstrip()
                fence_at = len(current) - len(line)
                fence_content = False

    flush()
    return chunks
