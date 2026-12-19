"""Tests for the shared embed colour tokens in cogs/common/theme.py (issue #287).

Stdlib only: theme.py has no imports of its own, so no stubs are needed and
this file passes both host-side (bare python3) and inside the bot container.

Run from ``src/``:

    python3 -m unittest tests.test_theme
"""

import pathlib
import unittest

from cogs.common import theme

TOKENS = (
    "ERROR",
    "SUCCESS",
    "WARNING",
    "WORKING",
    "PENDING",
    "HELP",
    "MUSIC",
    "QUEUE",
)


class TestThemeTokens(unittest.TestCase):
    def test_tokens_are_valid_discord_colours(self):
        for name in TOKENS:
            value = getattr(theme, name)
            self.assertIsInstance(value, int)
            self.assertGreaterEqual(value, 0)
            self.assertLessEqual(value, 0xFFFFFF)

    def test_random_fallback_range_is_pinned(self):
        # The random fallback for uncoloured embeds is an intentional
        # feature (owner-confirmed). Its range is pinned here so it can't
        # drift, and the hex lives only in theme.py.
        self.assertEqual(theme.RANDOM_MAX, 0xFFFFFF)

    def test_semantic_tokens_match_discord_named_colours(self):
        # Zero-visual-change contract: each equals the discord.Color value it
        # stands in for.
        self.assertEqual(theme.ERROR, 0xED4245)    # discord.Color.red
        self.assertEqual(theme.SUCCESS, 0x57F287)  # discord.Color.green
        self.assertEqual(theme.WARNING, 0xFEE75C)  # discord.Color.orange
        self.assertEqual(theme.HELP, 0x5865F2)     # discord.Color.blurple

    def test_music_accents_keep_their_existing_hexes(self):
        self.assertEqual(theme.MUSIC, 0xFF69B4)
        self.assertEqual(theme.QUEUE, 0x22FF33)


class TestRandomFallbackKept(unittest.TestCase):
    def test_messaging_keeps_the_random_colour_fallback(self):
        # Intentional feature: uncoloured embeds get a random edge colour.
        messaging = (
            pathlib.Path(__file__).resolve().parent.parent
            / "cogs"
            / "common"
            / "messaging.py"
        )
        source = messaging.read_text(encoding="utf-8")
        self.assertIn("random.randint(0, theme.RANDOM_MAX)", source)


if __name__ == "__main__":
    unittest.main()
