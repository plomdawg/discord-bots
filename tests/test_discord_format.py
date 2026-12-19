"""Tests for the Discord 2000-char chunking in cogs/claude/discord_format.py (issue #636).

The bug: when a single line inside a fenced code block is longer than the chunk
budget, ``chunk()`` hard-split the line but only the *first* fragment kept the
re-opened fence — the middle and last fragments went out bare, and the first
chunk was left with an empty ```` ``` ``` ```` pair.

The fix: every fragment of an oversized fenced line is emitted as a
self-contained block (own open + close fence, original lang tag), and an open
fence with no content yet is dropped instead of closed into an empty pair.

discord_format.py has zero imports, so it is loaded straight from its file path
via importlib — importing the ``cogs.claude`` package would pull in ``discord``.
Stdlib only, so this runs on bare host Python and inside the bot container.

Run from ``src/``:

    python3 -m unittest tests.test_discord_format
"""

import importlib.util
import pathlib
import unittest

_MODULE_PATH = (
    pathlib.Path(__file__).resolve().parent.parent / "cogs" / "claude" / "discord_format.py"
)
_spec = importlib.util.spec_from_file_location("discord_format_under_test", _MODULE_PATH)
discord_format = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(discord_format)

chunk = discord_format.chunk
LIMIT = 2000


def _fenced_content(chunks: list[str], fence: str) -> str:
    """Concatenate the content inside fenced blocks across all chunks.

    Newlines are dropped: a chunk boundary re-inserts one, so only the
    non-newline content is comparable to the original line(s).
    """
    out: list[str] = []
    inside = False
    for c in chunks:
        for line in c.split("\n"):
            if line.strip().startswith("```"):  # open ("```py") or close ("```")
                inside = not inside
            elif inside:
                out.append(line)
    return "".join(out)


class TestChunkBasics(unittest.TestCase):
    def test_empty_and_short(self):
        self.assertEqual(chunk(""), [])
        self.assertEqual(chunk("   \n\t "), [])
        self.assertEqual(chunk("short text"), ["short text"])
        self.assertEqual(chunk("a" * 2000), ["a" * 2000])  # exactly at the limit

    def test_single_oversized_line_outside_fence(self):
        text = "hello\n" + "y" * 3000
        chunks = chunk(text)
        self.assertTrue(all(len(c) <= LIMIT for c in chunks))
        self.assertEqual(chunks[0], "hello")
        # No fence may be invented for plain text.
        for c in chunks[1:]:
            self.assertNotIn("```", c)
        self.assertEqual("".join(chunks[1:]), "y" * 3000)

    def test_oversized_line_at_limit_boundary(self):
        chunks = chunk("a" * 2001)
        self.assertTrue(all(len(c) <= LIMIT for c in chunks))
        self.assertEqual(len(chunks), 2)
        self.assertEqual("".join(chunks), "a" * 2001)


class TestFenceCarriedAcrossBoundary(unittest.TestCase):
    def test_normal_fence_split_reopens_and_closes(self):
        text = "```py\n" + "a\n" * 1000 + "```"
        chunks = chunk(text)
        self.assertTrue(all(len(c) <= LIMIT for c in chunks))
        self.assertGreater(len(chunks), 1)
        self.assertTrue(chunks[0].startswith("```py\n"))
        self.assertTrue(chunks[0].endswith("```"))
        self.assertTrue(chunks[-1].startswith("```py\n"))
        self.assertTrue(chunks[-1].endswith("```"))
        self.assertEqual(_fenced_content(chunks, "```py"), "a" * 1000)

    def test_empty_fence_block_is_dropped_not_emitted(self):
        text = "```py\n```\n" + "z" * 2500
        chunks = chunk(text)
        self.assertTrue(all(len(c) <= LIMIT for c in chunks))
        # The empty ```py\n``` pair must not appear as a chunk.
        for c in chunks:
            self.assertNotEqual(c.strip(), "```py\n```")
        self.assertEqual("".join(chunks), "z" * 2500)


class TestOversizedLineInsideFence(unittest.TestCase):
    """The issue #636 case: every fragment must carry its own open+close fence."""

    def _run(self, text: str, fence: str, payload: str) -> list[str]:
        chunks = chunk(text)
        self.assertTrue(all(len(c) <= LIMIT for c in chunks), chunks)
        return chunks

    def test_every_fragment_is_self_contained(self):
        payload = "x" * 3000
        text = "```py\n" + payload + "\n```"
        chunks = self._run(text, "```py", payload)

        # Two fragments: 1978 + 1022 (piece_budget = 1988 - 6 - 4 = 1978).
        self.assertEqual(len(chunks), 2)
        for c in chunks:
            self.assertTrue(c.startswith("```py\n"), repr(c[:20]))
            self.assertTrue(c.endswith("\n```"), repr(c[-20:]))
        self.assertEqual(_fenced_content(chunks, "```py"), payload)

    def test_no_empty_fence_pair_and_no_orphan_fences(self):
        payload = "x" * 3000
        text = "```py\n" + payload + "\n```"
        chunks = self._run(text, "```py", payload)
        for c in chunks:
            lines = [ln for ln in c.split("\n") if ln.strip()]
            self.assertGreaterEqual(len(lines), 2, repr(c[:40]))  # open + >=1 content + close
            self.assertEqual(lines[0], "```py")
            self.assertEqual(lines[-1], "```")
            self.assertTrue(lines[1:-1])  # never an empty pair

    def test_bare_fence_keeps_lang_tag(self):
        payload = "x" * 3000
        text = "```\n" + payload + "\n```"
        chunks = self._run(text, "```", payload)
        for c in chunks:
            self.assertTrue(c.startswith("```\n"), repr(c[:20]))
            self.assertTrue(c.endswith("\n```"), repr(c[-20:]))
        self.assertEqual(_fenced_content(chunks, "```"), payload)

    def test_intro_text_before_fence_is_kept(self):
        payload = "x" * 3000
        text = "Here's the code:\n```py\n" + payload + "\n```"
        chunks = self._run(text, "```py", payload)
        self.assertEqual(chunks[0], "Here's the code:")
        for c in chunks[1:]:
            self.assertTrue(c.startswith("```py\n"))
            self.assertTrue(c.endswith("\n```"))
        self.assertEqual(_fenced_content(chunks, "```py"), payload)

    def test_consecutive_oversized_lines(self):
        p1, p2 = "x" * 3000, "y" * 3000
        text = "```py\n" + p1 + "\n" + p2 + "\n```"
        chunks = self._run(text, "```py", p1 + "\n" + p2)
        self.assertEqual(len(chunks), 4)
        for c in chunks:
            self.assertTrue(c.startswith("```py\n"))
            self.assertTrue(c.endswith("\n```"))
        self.assertEqual(_fenced_content(chunks, "```py"), p1 + p2)


class TestPathologicalFenceLine(unittest.TestCase):
    """Fence line so long that no room is left for content (piece_budget <= 0).

    Must not raise and must not silently drop the line's content — the agreed
    fallback is the plain hard split of the fence-prefixed line.
    """

    def test_no_exception_no_data_loss(self):
        fence = "```" + "a" * 1980  # 1983 chars; piece_budget = 1988 - 1984 - 4 = 0
        payload = "b" * 20
        text = fence + "\n" + payload + "\n```"  # 2004 chars total
        chunks = chunk(text)  # must not raise
        self.assertTrue(all(len(c) <= LIMIT for c in chunks), chunks)
        joined = "".join(c.replace("\n", "") for c in chunks)
        self.assertIn(payload, joined)  # content line fully preserved, in order
        self.assertIn(fence, joined)  # the fence line itself is preserved


if __name__ == "__main__":
    unittest.main()
