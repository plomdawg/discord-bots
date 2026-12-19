"""Tests for the hardened avatar fetch in cogs/forge.py (issue #263).

Stdlib only: ``discord``, ``PIL`` and ``requests`` are stubbed in
``sys.modules`` *only when the real packages are missing*, so this file
passes both host-side (bare python3) and inside the bot container (where
all three are installed).

Run from ``src/``:

    python3 -m unittest tests.test_forge
"""

import sys
import types
import unittest
from unittest import mock


# ---------------------------------------------------------------------------
# Dependency stubs (installed only when the real package is absent)
# ---------------------------------------------------------------------------


def _build_discord_stub() -> types.ModuleType:
    """A just-enough ``discord`` for importing cogs.forge and its helpers."""
    discord = types.ModuleType("discord")

    class Cog:  # base class for cogs
        pass

    class Interaction:
        pass

    class Member:
        pass

    class Message:
        pass

    class Embed:
        pass

    class File:
        pass

    class Color:
        @classmethod
        def red(cls):
            return cls()

        @classmethod
        def blue(cls):
            return cls()

    errors = types.ModuleType("discord.errors")

    class NotFound(Exception):
        pass

    errors.NotFound = NotFound

    interactions = types.ModuleType("discord.interactions")
    interactions.Interaction = Interaction

    ext = types.ModuleType("discord.ext")
    commands = types.ModuleType("discord.ext.commands")
    commands.Cog = Cog
    ext.commands = commands

    app_commands = types.ModuleType("discord.app_commands")

    def command(*args, **kwargs):
        # Identity stand-in for @app_commands.command(...)
        def decorator(fn):
            return fn

        return decorator

    def describe(*args, **kwargs):
        def decorator(fn):
            return fn

        return decorator

    app_commands.command = command
    app_commands.describe = describe

    discord.Interaction = Interaction
    discord.Member = Member
    discord.Message = Message
    discord.Embed = Embed
    discord.File = File
    discord.Color = Color
    discord.errors = errors
    discord.ext = ext
    discord.interactions = interactions
    discord.app_commands = app_commands
    return discord


def _build_pil_stub() -> types.ModuleType:
    pil = types.ModuleType("PIL")
    image = types.ModuleType("PIL.Image")

    class Resampling:
        LANCZOS = "LANCZOS"

    def new(*args, **kwargs):
        raise NotImplementedError("PIL stub")

    def open(*args, **kwargs):  # noqa: A001 - mirrors PIL.Image.open
        raise NotImplementedError("PIL stub")

    image.Resampling = Resampling
    image.new = new
    image.open = open
    pil.Image = image
    return pil


def _build_requests_stub() -> types.ModuleType:
    requests_stub = types.ModuleType("requests")

    class HTTPError(Exception):
        pass

    class ConnectionError(Exception):  # noqa: A001 - mirrors requests' name
        pass

    class Timeout(Exception):
        pass

    def get(*args, **kwargs):
        raise AssertionError("requests.get must be mocked in tests")

    def post(*args, **kwargs):
        raise AssertionError("requests.post must be mocked in tests")

    requests_stub.HTTPError = HTTPError
    requests_stub.ConnectionError = ConnectionError
    requests_stub.Timeout = Timeout
    requests_stub.get = get
    requests_stub.post = post
    return requests_stub


def _install_stubs() -> None:
    try:
        import discord  # noqa: F401
    except ImportError:
        discord_stub = _build_discord_stub()
        sys.modules["discord"] = discord_stub
        sys.modules["discord.ext"] = discord_stub.ext
        sys.modules["discord.ext.commands"] = discord_stub.ext.commands
        sys.modules["discord.errors"] = discord_stub.errors
        sys.modules["discord.interactions"] = discord_stub.interactions
        sys.modules["discord.app_commands"] = discord_stub.app_commands

    try:
        import PIL  # noqa: F401
    except ImportError:
        pil_stub = _build_pil_stub()
        sys.modules["PIL"] = pil_stub
        sys.modules["PIL.Image"] = pil_stub.Image

    try:
        import requests  # noqa: F401
    except ImportError:
        sys.modules["requests"] = _build_requests_stub()


_install_stubs()

from cogs import forge  # noqa: E402


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

AVATAR_URL = "https://cdn.discordapp.com/avatars/123/abc123.png"
FIXED_ERROR = "could not fetch Plom's avatar — try again"


def _make_user(display_name="Plom") -> mock.Mock:
    user = mock.Mock()
    user.display_name = display_name
    user.display_avatar.url = AVATAR_URL
    return user


def _make_cog(send_error_side_effect=None):
    bot = mock.Mock()
    bot.messaging.send_error = mock.AsyncMock(side_effect=send_error_side_effect)
    cog = forge.Forge(bot)
    return cog, bot


def _command(name: str):
    """Resolve a cog command to its plain callable (real or stubbed discord)."""
    attr = getattr(forge.Forge, name)
    return getattr(attr, "callback", attr)


# ---------------------------------------------------------------------------
# _fetch_avatar_bytes
# ---------------------------------------------------------------------------


class FetchAvatarBytesTests(unittest.TestCase):
    def test_passes_timeout_and_returns_content(self):
        with mock.patch.object(forge.requests, "get") as mock_get:
            mock_get.return_value.content = b"png-bytes"
            mock_get.return_value.raise_for_status.return_value = None

            result = forge._fetch_avatar_bytes(AVATAR_URL)

        self.assertEqual(result, b"png-bytes")
        mock_get.assert_called_once_with(AVATAR_URL, timeout=30)

    def test_non_200_raises(self):
        with mock.patch.object(forge.requests, "get") as mock_get:
            mock_get.return_value.raise_for_status.side_effect = (
                forge.requests.HTTPError("404 Client Error")
            )

            with self.assertRaises(forge.requests.HTTPError):
                forge._fetch_avatar_bytes(AVATAR_URL)

    def test_connection_error_raises(self):
        with mock.patch.object(forge.requests, "get") as mock_get:
            mock_get.side_effect = forge.requests.ConnectionError("no route")

            with self.assertRaises(forge.requests.ConnectionError):
                forge._fetch_avatar_bytes(AVATAR_URL)


# ---------------------------------------------------------------------------
# /chad end-to-end (failure path)
# ---------------------------------------------------------------------------


class ChadFailureTests(unittest.IsolatedAsyncioTestCase):
    async def test_fetch_failure_sends_fixed_copy_without_details(self):
        cog, bot = _make_cog()
        interaction = mock.Mock()
        user = _make_user()

        with mock.patch.object(forge.requests, "get") as mock_get:
            mock_get.side_effect = forge.requests.ConnectionError(
                "boom: secret internal detail"
            )
            result = await _command("chad")(cog, interaction, user)

        self.assertIsNone(result)

        # Exactly one error reply, addressed to the interaction, with the
        # byte-exact fixed copy — no URL, no exception text.
        bot.messaging.send_error.assert_awaited_once()
        args, kwargs = bot.messaging.send_error.await_args
        self.assertIs(args[0], interaction)
        text = kwargs["text"]
        self.assertEqual(text, FIXED_ERROR)
        self.assertNotIn(AVATAR_URL, text)
        self.assertNotIn("cdn.discordapp.com", text)
        self.assertNotIn("boom: secret internal detail", text)
        self.assertNotIn("ConnectionError", text)

        # The log line carries the exception class and the URL.
        log_lines = [str(call.args) for call in bot.log.call_args_list]
        self.assertTrue(
            any(
                "ConnectionError" in line and AVATAR_URL in line
                for line in log_lines
            ),
            f"no log line with class + URL found in {log_lines}",
        )

    async def test_channel_fallback_when_interaction_send_fails(self):
        cog, bot = _make_cog(
            send_error_side_effect=[
                RuntimeError("interaction response window closed"),
                None,  # the channel send succeeds
            ]
        )
        interaction = mock.Mock()
        user = _make_user()

        with mock.patch.object(forge.requests, "get") as mock_get:
            mock_get.side_effect = forge.requests.Timeout("timed out")
            await _command("chad")(cog, interaction, user)

        self.assertEqual(bot.messaging.send_error.await_count, 2)
        first_args, first_kwargs = bot.messaging.send_error.await_args_list[0]
        second_args, second_kwargs = bot.messaging.send_error.await_args_list[1]
        self.assertIs(first_args[0], interaction)
        self.assertIs(second_args[0], interaction.channel)
        self.assertEqual(first_kwargs["text"], FIXED_ERROR)
        self.assertEqual(second_kwargs["text"], FIXED_ERROR)


if __name__ == "__main__":
    unittest.main()
