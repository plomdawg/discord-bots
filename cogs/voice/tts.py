import pathlib
import random
import re
import time
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from cogs.audio.types import AudioTrack
from cogs.common import utils
from cogs.common.messaging import bold, code, quoted_text
from cogs.voice.tts_fish import generate_dialogue_audio, get_fish_voices
from cogs.voice.tts_piper import get_piper_voices
from cogs.voice.tts_types import Voice

if TYPE_CHECKING:
    from bots.voicebot import VoiceBot

MAX_TTS_LENGTH = 500

# TTS plays at full volume, independent of the music-tuned player volume (~0.30).
TTS_VOLUME = 1.0

# The directory where audio files are stored.
AUDIO_DIRECTORY = pathlib.Path("audio/tts")
AUDIO_DIRECTORY.mkdir(parents=True, exist_ok=True)


class ReplayView(discord.ui.View):
    """A real Discord button attached to a TTS reply, to replay it.

    Used instead of a 🔄 reaction (reactions weren't reliably showing in the
    client). Re-runs the original command when clicked.
    """

    def __init__(self, cog: "TTS", original_message: discord.Message):
        super().__init__(timeout=3600)
        self.cog = cog
        self.original_message = original_message

    @discord.ui.button(emoji="🔄", label="Replay", style=discord.ButtonStyle.secondary)
    async def replay(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        await interaction.response.defer()
        await self.cog.handle_message_tts(self.original_message, interaction.user)


class TTS(commands.Cog):
    def __init__(self, bot: "VoiceBot"):
        self.bot = bot
        self.voices: list[Voice] = []
        self.enable_message_handler = True  # Flag to control message handling
        # Maps a reply-embed message id → the original command message, so the 🔄
        # replay button (added to the bot's reply) can re-run the original request.
        self.replay_map: dict = {}

    def _remember_replay(self, response, original) -> None:
        """Record reply-embed → original command so its 🔄 can replay."""
        if response is None:
            return
        self.replay_map[response.id] = original
        if len(self.replay_map) > 200:  # keep the map bounded
            for key in list(self.replay_map)[:-200]:
                del self.replay_map[key]

    def log(self, message: str):
        """Log a message to the bot."""
        self.bot.log(f"[TTS] {message}")

    @app_commands.command(name="reload-voices", description="Reload the TTS voices")
    async def reload_voices(self, interaction: discord.Interaction):
        """Reload the TTS voices."""
        start = time.time()
        self.load_voices()
        end = time.time()
        await interaction.response.send_message(
            f"Voices reloaded in {end - start:.2f} seconds ✔️"
        )

    def load_voices_from_source(self, get_voices_func, source_name: str):
        """Load voices from a source and log them.

        Args:
            get_voices_func: Function that returns a list of voices
            source_name: Name of the voice source for logging
        """
        self.log(f"Loading voices from {source_name}...")
        voices = get_voices_func()
        self.log(f"Loaded {len(voices)} voices from {source_name}:")
        for voice in voices:
            self.log(f" - [{voice.category}] {voice.name} - {voice.description}")
        self.voices.extend(voices)
        return voices

    @commands.Cog.listener()
    async def on_ready(self):
        """Load the voices."""
        self.load_voices()

    def load_voices(self):
        self.voices.clear()
        # Load ElevenLabs voices
        # self.load_voices_from_source(
        #    lambda: get_elevenlabs_voices(self.bot.secrets.get("ELEVENLABS_API_KEY")),
        #    "ElevenLabs",
        # )

        # Load Piper voices
        self.load_voices_from_source(get_piper_voices, "Piper")

        # Load plomtts voices
        self.load_voices_from_source(get_fish_voices, "PlomTTS")

    def get_voice_by_name(self, name: str) -> Voice | None:
        """Get a voice by name, case insensitive."""
        name = name.lower()
        for voice in self.voices:
            if voice.name.lower() == name:
                return voice
        return None

    def get_voice_and_text(self, message) -> "tuple[Voice, str]":
        """Get the voice for a message and return the cleaned text with voice name removed.
        Args:
            message: The message to get the voice for.
        Returns:
            tuple: (voice, cleaned_text) where voice is the Voice object (random if no match),
                   and cleaned_text is the text with the voice name stripped out
        """
        # Remove prefix and split into words
        content_without_prefix = message.content[len(self.bot.prefix) :].strip()
        words = content_without_prefix.split()

        if not words:
            # No text at all, return random voice and empty text
            voice = random.Random(message.id).choice(list(self.voices))
            return voice, ""

        best_match, best_words_matched = self._match_leading_words(words)
        if best_match:
            cleaned_text = " ".join(words[best_words_matched:]).strip()
            return best_match, cleaned_text

        # No match found, return random voice and original text
        voice = random.Random(message.id).choice(list(self.voices))
        return voice, content_without_prefix

    # Words that never select a voice on their own ("the quick fox" must not pick a voice).
    _NAME_STOPWORDS = {"of", "the", "and", "to", "a"}

    @staticmethod
    def _norm_word(word: str) -> str:
        """Lowercase and drop punctuation, so `Nature's` == `natures` and `Anti-Mage` == `antimage`."""
        return re.sub(r"[^a-z0-9]", "", word.lower())

    def _match_leading_words(self, words: "list[str]") -> "tuple[Voice | None, int]":
        """Match the first N words against whole words of a voice name.

        Returns (voice, words_consumed), or (None, 0). Matching is on whole words only
        (a substring match let ordinary words like "the"/"can"/"one" pick a voice), ignoring
        punctuation and spacing, so `anti mage`, `antimage` and `natures prophet` all work.
        Rules:
          - more matched words wins; on a tie the full name beats a partial one, then the
            first voice in list order (so `pudge` is Pudge, not `Pudge - The Toy Butcher`)
          - one word alone only matches the part of a name before " - " (persona names such
            as `One True King` need two or more words), and never a stopword
          - under 3 characters only matches a complete name (`io`)
        """
        user = [self._norm_word(w) for w in words[:8]]
        best = None  # (words_matched, is_full_name, voice)
        for voice in self.voices:
            base_words = len(
                [w for w in voice.name.split(" - ")[0].split() if self._norm_word(w)]
            )
            name_words = [n for n in (self._norm_word(w) for w in voice.name.split()) if n]
            full = "".join(name_words)
            for count in range(1, len(user) + 1):
                key = "".join(user[:count])
                if not key or not user[count - 1]:
                    continue
                is_full = key == full
                if not is_full:
                    if len(key) < 3 or key in self._NAME_STOPWORDS:
                        continue
                    hit = False
                    for i in range(len(name_words)):
                        for j in range(i + 1, len(name_words) + 1):
                            if "".join(name_words[i:j]) != key:
                                continue
                            # A single typed word may only hit the hero/base part.
                            if count == 1 and j > base_words:
                                continue
                            hit = True
                    if not hit:
                        continue
                rank = (count, is_full)
                if best is None or rank > best[:2]:
                    best = (count, is_full, voice)
        if best is None:
            return None, 0
        return best[2], best[0]

    def _match_voice_by_name(self, name: str) -> "Voice | None":
        """Resolve a voice-name string to a Voice (exact, else whole-word match). None if no match."""
        name_l = name.strip().lower()
        for voice in self.voices:  # exact match wins, even for short names like "Io"
            if voice.name.lower() == name_l:
                return voice
        words = name_l.split()
        voice, count = self._match_leading_words(words)
        if voice and count == len(words):
            return voice
        return None

    def parse_dialogue(
        self, content_without_prefix: str, seed=0
    ) -> "list[tuple[Voice, str]] | None":
        """Parse a multi-voice dialogue: `Voice: line | Voice: line | ...`.

        A segment without a recognized `Voice:` prefix gets a random voice (like the
        single-voice path), so `Kratos: Boy! | [laugh] hi | Kratos: bye` works. To avoid
        hijacking ordinary messages that merely contain `|`, at least one segment must be
        explicitly named, and there must be ≥2 turns; otherwise returns None.
        """
        if "|" not in content_without_prefix:
            return None

        turns: "list[tuple[Voice, str]]" = []
        any_named = False
        for i, segment in enumerate(content_without_prefix.split("|")):
            segment = segment.strip()
            if not segment:
                continue
            voice = None
            line = segment
            if ":" in segment:
                name, _, rest = segment.partition(":")
                matched = self._match_voice_by_name(name)
                if matched is not None:
                    voice, line, any_named = matched, rest.strip(), True
            if not line:
                continue
            if voice is None:
                # No (recognized) name → random voice, deterministic per turn for replay.
                voice = random.Random(f"{seed}-{i}").choice(list(self.voices))
            turns.append((voice, line))

        if not any_named or len(turns) < 2:
            return None
        return turns

    async def play(
        self, voice_channel: discord.VoiceChannel, voice_name: str, text: str
    ) -> None:
        """Play TTS in a voice channel.

        Args:
            voice_channel: The voice channel to play in
            voice_name: Name of the voice to use
            text: Text to speak
        """
        # Get the voice
        voice = self.get_voice_by_name(voice_name)
        if not voice:
            self.log(f"Voice not found: {voice_name}")
            return

        # Set the audio path
        mp3_path = AUDIO_DIRECTORY / f"{int(time.time())}.mp3"

        # Generate and save the audio
        try:
            if not mp3_path.exists():
                self.log(f"[{voice.name}] Generating TTS audio: {mp3_path}")
                voice.save_audio(text, mp3_path)
        except Exception as e:
            self.log(f"Error generating audio: {e}")
            return

        # Play the audio
        try:
            track = AudioTrack(name=mp3_path.stem, path=mp3_path)
            await self.bot.audio.play(voice_channel, track)
        except Exception as e:
            self.log(f"Error playing audio: {e}")
            return

    @commands.Cog.listener()
    @utils.ignore_self
    async def on_message(self, message: discord.Message):
        if not self.enable_message_handler:
            return

        # Help message.
        if message.content.startswith(self.bot.prefix + "help"):
            await self.send_help(message.channel)
            return

        # Play TTS messages that start with the prefix.
        if message.content.startswith(self.bot.prefix):
            await self.handle_message_tts(message, message.author)

    @commands.Cog.listener()
    @utils.ignore_self
    async def on_reaction_add(self, reaction: discord.Reaction, user: discord.User):
        if not self.enable_message_handler:
            return

        # Replay TTS if the reaction is a 🔄. The button lives on the bot's reply
        # embed, so map it back to the original command; fall back to the reacted
        # message for older replies that carried the button directly.
        if reaction.emoji == "🔄":
            original = self.replay_map.get(reaction.message.id, reaction.message)
            await self.handle_message_tts(original, user)

    def _dota_hero_names(self) -> "set[str]":
        """Lowercased Dota hero names (from dotabase), used to fold hero voices in the help."""
        if getattr(self, "_dota_heroes", None) is None:
            try:
                from dotabase import Hero, dotabase_session

                self._dota_heroes = {
                    hero.localized_name.lower()
                    for hero in dotabase_session().query(Hero)
                }
            except Exception:  # dotabase missing/broken: just list every voice
                self._dota_heroes = set()
        return self._dota_heroes

    def _is_dota_voice(self, voice: "Voice") -> bool:
        """True for a hero voice (`Pudge`) or one of its personas (`Pudge - The Toy Butcher`)."""
        return voice.name.split(" - ")[0].lower() in self._dota_hero_names()

    async def send_help(self, channel):
        """Send the help message to the channel.

        Kept well under one embed (2048 chars): the ~160 Dota hero voices are summarised
        in one line instead of listed, since listing them split the message mid-name.
        """
        prefix = self.bot.prefix
        text = (
            f"🗣️ {bold('Usage')}: `{prefix}[text]` or `{prefix}[voice] [text]`\n\n"
            f"🎭 {bold('Effects')}: put tags in `[brackets]` anywhere, e.g. `[laugh]` "
            "`[whispers]` `[angry]` `[shouting]` `[slow down]`. Any description works.\n"
            f"`{prefix}Oh no... [whispers] they're coming.`\n\n"
            f"💬 {bold('Multi-voice')}: `Voice: line | Voice: line` (up to 5 voices)\n"
            f"`{prefix}Kratos: Boy! | Sam: [laugh] Hi there | Kratos: bye`\n\n"
        )

        dota = [voice for voice in self.voices if self._is_dota_voice(voice)]
        if dota:
            text += (
                f"🎮 {bold('Dota 2')}: any hero by name ({len(dota)} voices), e.g. "
                f"`{prefix}pudge fresh meat`. Personas too: `{prefix}toy butcher hi`\n\n"
            )

        others = [voice for voice in self.voices if not self._is_dota_voice(voice)]
        for category in sorted(set(voice.category for voice in others)):
            names = sorted(v.name for v in others if v.category == category)
            text += f"🎙️ {bold(category)}: " + " ".join(code(n) for n in names) + "\n"

        await self.bot.messaging.send_embed(
            channel, text=text.rstrip(), color=discord.Color.dark_purple()
        )

    async def handle_message_tts(self, message: discord.Message, user):
        """Processes a TTS message. May be triggered by on_message() or on_reaction()

        Args:
            message: The Discord message containing the TTS request
            user: The user who triggered the TTS (may be different from message author)
        """
        if not await self.bot.utils.author_has_voice(message, "use TTS"):
            return

        # Remove the existing replay button.
        await self.bot.messaging.remove_reactions(message)

        # Multi-voice dialogue?  `;Voice: line | Voice: line` (unnamed turn → random voice)
        dialogue = self.parse_dialogue(
            message.content[len(self.bot.prefix) :].strip(), seed=message.id
        )
        if dialogue:
            return await self.handle_dialogue_tts(message, user, dialogue)

        # Extract and validate the text
        text = message.content[len(self.bot.prefix) :].strip()
        if len(text) > MAX_TTS_LENGTH:
            error = (
                f"Message too long, please keep it under {MAX_TTS_LENGTH} characters."
            )
            return await self.fail(message, error)

        try:
            # Get the voice and cleaned text
            voice, text = self.get_voice_and_text(message)

            # Set the audio path.
            mp3_path = AUDIO_DIRECTORY / f"{message.id}.mp3"

            # Build the footer text
            # 🗨️ plomdawg 🔁 plomdawg 💰 $0 ⌚ 7.75 seconds
            footer_parts = [f"🗨️ {message.author.name}"]

            # Add replay info if applicable
            if user != message.author or mp3_path.exists():
                footer_parts.append(f"🔁 {user.name}")

            # Add cost info
            cost_text = "💰 "
            if mp3_path.exists():
                cost_text += "$0"
            else:
                cost_text += f"{voice.calculate_cost(text)}"
            footer_parts.append(cost_text)

            # Combine the footer parts.
            footer = " ".join(footer_parts)

            # Use a loading gif for the footer icon
            footer_icon = "https://media.tenor.com/-n8JvVIqBXkAAAAM/dddd.gif"

            # Send initial response
            response = await self.bot.messaging.send_embed(
                channel=message.channel,
                title=f"{voice.name} 🗣️",
                text=quoted_text(text),
                color=discord.Color.light_gray(),
                thumbnail=(
                    None
                    if getattr(voice, "avatar_path", None)
                    else voice.avatar or None
                ),
                thumbnail_file=getattr(voice, "avatar_path", None),
                footer=footer,
                footer_icon=footer_icon,
            )

            # Attach a real Replay button to the reply (reactions weren't showing).
            try:
                await response.edit(view=ReplayView(self, message))
                self.log(f"[replay] attached button to reply {response.id}")
            except Exception as e:
                self.log(f"[replay] FAILED to attach button: {type(e).__name__}: {e}")

            # Generate and save the audio
            start_time = time.time()
            try:
                if not mp3_path.exists():
                    self.log(f"[{voice.name}] Generating TTS audio: {mp3_path}")
                    voice.save_audio(text, mp3_path)
            except Exception as e:
                return await self.fail(message, str(e))

            duration = time.time() - start_time
            self.log(f"Generated in {duration:.2f} seconds")
            footer += f" ⌚ {duration:.2f} seconds"
            try:
                # Update embed to show processing
                await self.bot.messaging.edit_embed(
                    message=response,
                    color=discord.Color.blue(),
                    footer=footer,
                )

                # Play the audio (full volume — louder than the music default)
                track = AudioTrack(name=mp3_path.stem, path=mp3_path, volume=TTS_VOLUME)
                await self.bot.audio.play(user.voice.channel, track)

                # Update embed to show success
                await self.bot.messaging.edit_embed(
                    message=response, color=discord.Color.green()
                )
            except Exception as e:
                return await self.fail(message, str(e))

        except Exception as e:
            error = f"An unexpected error occurred: {str(e)}"
            return await self.fail(message, error)

    async def handle_dialogue_tts(self, message, user, turns):
        """Generate and play a multi-voice dialogue (list of (Voice, text) turns)."""
        total_len = sum(len(line) for _, line in turns)
        if total_len > MAX_TTS_LENGTH:
            return await self.fail(
                message,
                f"Dialogue too long, please keep it under {MAX_TTS_LENGTH} characters.",
            )

        try:
            mp3_path = AUDIO_DIRECTORY / f"{message.id}.mp3"

            # Embed body: one line per turn; title lists the distinct speakers.
            body = "\n".join(f"{bold(voice.name)}: {line}" for voice, line in turns)
            speakers = ", ".join(dict.fromkeys(voice.name for voice, _ in turns))

            footer_parts = [f"🗨️ {message.author.name}"]
            if user != message.author or mp3_path.exists():
                footer_parts.append(f"🔁 {user.name}")
            footer_parts.append("💰 $0")
            footer = " ".join(footer_parts)
            footer_icon = "https://media.tenor.com/-n8JvVIqBXkAAAAM/dddd.gif"

            response = await self.bot.messaging.send_embed(
                channel=message.channel,
                title=f"🗣️ Dialogue — {speakers}",
                text=body,
                color=discord.Color.light_gray(),
                footer=footer,
                footer_icon=footer_icon,
            )

            # Attach a real Replay button to the reply (reactions weren't showing).
            try:
                await response.edit(view=ReplayView(self, message))
                self.log(f"[replay] attached button to reply {response.id}")
            except Exception as e:
                self.log(f"[replay] FAILED to attach button: {type(e).__name__}: {e}")

            # Generate the dialogue audio
            start_time = time.time()
            try:
                if not mp3_path.exists():
                    self.log(f"[dialogue] Generating {len(turns)} turns: {mp3_path}")
                    generate_dialogue_audio(
                        [(voice.name, line) for voice, line in turns], mp3_path
                    )
            except Exception as e:
                return await self.fail(message, str(e))

            duration = time.time() - start_time
            self.log(f"Generated dialogue in {duration:.2f} seconds")
            footer += f" ⌚ {duration:.2f} seconds"
            try:
                await self.bot.messaging.edit_embed(
                    message=response, color=discord.Color.blue(), footer=footer
                )
                track = AudioTrack(name=mp3_path.stem, path=mp3_path, volume=TTS_VOLUME)
                await self.bot.audio.play(user.voice.channel, track)
                await self.bot.messaging.edit_embed(
                    message=response, color=discord.Color.green()
                )
            except Exception as e:
                return await self.fail(message, str(e))

        except Exception as e:
            return await self.fail(message, f"An unexpected error occurred: {str(e)}")

    async def fail(self, message: discord.Message, error: str):
        """Send a failure message to the user."""
        await self.bot.messaging.add_reactions(message, ["❌"])
        await self.bot.messaging.send_embed(
            message.channel,
            text=error,
            color=discord.Color.red(),
        )


async def setup(bot: "VoiceBot"):
    await bot.add_cog(TTS(bot))
