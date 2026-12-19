"""Shared embed colour tokens for all four bots.

The Discord equivalent of the plom.one web apps' design tokens: one module,
every cog imports from it. Plain ints with no ``discord`` import, so this
file (and its tests) run anywhere, including bare host Python.

Each semantic token equals an existing ``discord.Color`` named value, so
pointing the ~20 named call sites here is a zero-visual-change follow-up.
"""

# discord.Color.red
ERROR = 0xED4245
# discord.Color.green
SUCCESS = 0x57F287
# discord.Color.orange
WARNING = 0xFEE75C
# In-progress blue (no named discord.Color equivalent)
WORKING = 0x3498DB
# Pending / neutral — discord.Color.greyple
PENDING = 0x95A5A6
# discord.Color.blurple
HELP = 0x5865F2
# Music accents (previously hard-coded per cog)
MUSIC = 0xFF69B4  # now playing — hot pink
QUEUE = 0x22FF33  # queue / volume — neon green
# Upper bound of the intentional random fallback for uncoloured embeds
# (messaging.py). Random is a feature (owner-confirmed); the range lives
# here so the only hex in the tree stays in this file.
RANDOM_MAX = 0xFFFFFF
