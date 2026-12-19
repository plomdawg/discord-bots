import asyncio
import enum
import pathlib
import random
from typing import TYPE_CHECKING, List, Optional

import discord

from cogs.audio.utils import format_duration
from cogs.common import theme

if TYPE_CHECKING:
    from bot import DiscordBot

# The directory where audio files are stored.
AUDIO_DIRECTORY = pathlib.Path("audio")
AUDIO_DIRECTORY.mkdir(parents=True, exist_ok=True)


class AudioTrack:
    def __init__(self, **kwargs) -> None:
        # The unique name/id of the track.
        self.name = kwargs.get("name")
        # The URL of the track (if it's a URL-based track)
        self.source_url = kwargs.get("source_url")
        # The path to the audio file (if it's a local file)
        self.path = kwargs.get("path") or (
            AUDIO_DIRECTORY / f"{self.name}.mp3" if self.name else None
        )
        # Current position in the track.
        self.position = 0
        # Track metadata
        self.title = kwargs.get("title")
        self.data = kwargs.get("data")
        # Track duration in seconds
        self.duration = kwargs.get("duration", 0)
        # YouTube URL for the track
        self.youtube_url = kwargs.get("youtube_url")
        # Spotify URL for the track
        self.spotify_url = kwargs.get("spotify_url")
        # Optional per-track volume override (e.g. TTS plays louder than the
        # music-tuned player default). None → use the player's volume.
        self.volume_override = kwargs.get("volume")
        # Thumbnail URL for the track
        self.thumbnail = kwargs.get("thumbnail")
        # User who requested the track
        self.user = kwargs.get("user")
        # Link to display (YouTube or Spotify URL)
        self.link = kwargs.get("link") or self.youtube_url or self.spotify_url

    def __str__(self):
        return f"{self.title} - {self.duration} - {self.youtube_url}"

    async def audio_source(self, volume: float) -> discord.PCMVolumeTransformer:
        """Returns an appropriate audio source for this track."""
        # For local files, use the path directly
        if self.path and self.path.exists():
            source = str(self.path)
        else:
            # Use the source URL directly (should be a streaming URL)
            source = self.source_url
            if not source:
                raise ValueError("No audio source available for this track")

        # Reconnect options are only valid for HTTP streams, not local files
        ffmpeg_before_options = (
            "-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5"
            if self.source_url
            else ""
        )
        ffmpeg_options = f"-vn -ss {self.position}"

        return discord.PCMVolumeTransformer(
            discord.FFmpegPCMAudio(
                source=source,
                before_options=ffmpeg_before_options,
                options=ffmpeg_options,
            ),
            volume=self.volume_override if self.volume_override is not None else volume,
        )


class RepeatMode(enum.Enum):
    OFF = 0
    ALL = 1
    ONE = 2


class AudioQueue:
    """A queue of audio tracks with a pointer to the current track."""

    def __init__(self, bot: "DiscordBot"):
        self.bot = bot
        self.tracks: List[AudioTrack] = []
        self.position: int = 0
        self.queue_message = None
        self.repeat_mode = RepeatMode.OFF

    @property
    def current_track(self) -> Optional[AudioTrack]:
        """Returns the current track."""
        try:
            return self.tracks[self.position]
        except IndexError:
            return None

    @property
    def next_track(self):
        if self.position < len(self.tracks):
            return self.tracks[self.position]
        return None

    def add(self, track: AudioTrack):
        """Adds a track to the queue."""
        self.tracks.append(track)

    def add_next(self, track: AudioTrack):
        """Adds a track to the queue up next."""
        self.tracks.insert(self.position + 1, track)

    def add_list(self, tracks: List[AudioTrack]):
        """Adds a list of tracks to the queue."""
        self.tracks.extend(tracks)

    def add_list_next(self, tracks: List[AudioTrack]):
        """Adds a list of tracks to the queue up next."""
        for track in reversed(tracks):
            self.add_next(track)

    def clear(self) -> List[AudioTrack]:
        """Clears the queue and resets the position. Returns the skipped tracks."""
        cleared_tracks = self.tracks[self.position :]
        self.tracks = []
        self.position = 0
        return cleared_tracks

    def format_queue(self):
        """Returns a track list with the current track highlighted"""
        max_tracks = 10
        track_list = ""

        # Find the start and end of what we should print
        queue_length = len(self.tracks)

        # case 0: no tracks in queue
        if len(self.tracks) == 0:
            return "(empty)"

        # case 1: queue is shorter than max tracks, print the whole thing
        if queue_length <= max_tracks:
            start = 0
            end = queue_length

        # case 2: less than max_tracks away from the current track - print old tracks
        elif self.position - 1 + max_tracks > queue_length:
            start = queue_length - max_tracks
            if start < 0:
                start = 0
            end = queue_length

        # case 3: more than max_tracks away from current track - print current and next few
        else:
            start = max(0, self.position - 1)
            end = self.position + max_tracks

        for i, track in enumerate(self.tracks[start:end]):
            # Nicely format the duration
            duration = format_duration(track.duration)

            # Limit name length
            length = 41 - len(duration)

            # Add a triangle to the current track
            symbol = "⭄" if self.position == start + i else "--"

            # Remove brackets from track title and limit length
            title = (track.title or track.name or "Unknown")[:length].translate(
                str.maketrans(dict.fromkeys("[]()"))
            )

            track_list += " {} {} [{}]({}) ({})\n".format(
                symbol, start + i, title, track.youtube_url or "#", duration
            )

            if i == max_tracks:
                break

        return track_list

    def increment_position(self):
        """Move the position pointer to the next track, obeying repeat mode."""
        # Do not move if repeat one is set.
        if self.repeat_mode == RepeatMode.ONE:
            return

        # Move to the next track.
        self.position += 1

        # Hit the end of the queue.
        if len(self.tracks) <= self.position:
            if self.repeat_mode == RepeatMode.ALL:
                self.position = 0

    async def send_queue_message(self, channel):
        """Deletes existing queue message and sends a new one.

        Args:
            channel: discord.TextChannel to send the message
        """
        # Delete old message
        if self.queue_message:
            await self.bot.messaging.delete_message(self.queue_message)
        self.queue_message = None

        # Send the new message
        embed = discord.Embed(color=theme.QUEUE, title="Song Queue ♫")
        embed.description = self.format_queue()
        self.queue_message = await channel.send(embed=embed)

        # Non-empty queue - add shuffle button
        if self.tracks:
            await self.bot.messaging.add_reactions(self.queue_message, ["🔀"])

        return self.queue_message

    async def shuffle(self):
        """Shuffles the tracks beyond the current position"""
        if len(self.tracks) > self.position + 1:
            temp = self.tracks[self.position + 1 :]
            random.shuffle(temp)
            self.tracks[self.position + 1 :] = temp

        await self.update_queue_message()

    async def update_queue_message(self):
        """Updates Queue message if it exists."""
        if self.queue_message is not None and self.queue_message.embeds:
            embed = self.queue_message.embeds[0]
            embed.description = self.format_queue()
            try:
                await self.queue_message.edit(embed=embed)
            except discord.errors.NotFound:
                pass


class AudioPlayerStatus(enum.Enum):
    PLAYING = 1
    PAUSED = 2
    STOPPED = 3
    CONTINUING = 4


class AudioPlayer:
    def __init__(self, bot: "DiscordBot", guild: discord.Guild):
        self.bot = bot
        self.guild = guild
        self.queue = AudioQueue(bot)
        self.voice_client = None
        self.volume = 0.30
        self.current_source: Optional[discord.PCMVolumeTransformer] = None
        self.status = AudioPlayerStatus.STOPPED

    async def connect(
        self, voice_channel: discord.VoiceChannel
    ) -> Optional[discord.VoiceClient]:
        """Connects to a voice channel. Returns the voice channel or None if error"""
        # Check if we already have a connected voice client
        if self.voice_client and self.voice_client.is_connected():
            # If we're already in the requested channel, just return
            if self.voice_client.channel == voice_channel:
                return self.voice_client

            # Only move if the current channel is empty of non-bot users
            if (
                isinstance(self.voice_client.channel, discord.VoiceChannel)
                and len([m for m in self.voice_client.channel.members if not m.bot])
                == 0
            ):
                try:
                    self.bot.log(
                        f"Moving from {self.voice_client.channel.name} to {voice_channel.name}"
                    )
                    await self.voice_client.move_to(voice_channel)
                except Exception as e:
                    self.bot.error(f"Failed to move to channel: {e}")
            return self.voice_client

        # Find the voice client for this server
        for vc in self.bot.voice_clients:
            if isinstance(vc, discord.VoiceClient) and vc.guild == voice_channel.guild:
                self.voice_client = vc
                break
        else:
            self.voice_client = None

        # If we found an existing client but it's not connected, clean it up
        if self.voice_client and not self.voice_client.is_connected():
            try:
                self.bot.log(f"Disconnecting voice client: {self.voice_client.channel}")
                await self.voice_client.disconnect(force=True)
            except:
                pass
            self.voice_client = None

        # Connect if we don't have a connected client
        if self.voice_client is None:
            try:
                self.bot.log(
                    f"Attempting to connect to voice channel: {voice_channel.name}"
                )
                self.voice_client = await voice_channel.connect(
                    timeout=5, reconnect=False
                )

                # Verify connection was successful
                if not self.voice_client.is_connected():
                    self.bot.error("Voice connection failed immediately after connect")
                    return None

                self.bot.log(
                    f"Successfully connected to voice channel: {voice_channel.name}"
                )

            except discord.errors.ClientException as e:
                self.bot.error(f"ClientException during voice connect: {e}")
                return None
            except asyncio.TimeoutError as e:
                self.bot.error(f"TimeoutError during voice connect: {e}")
                return None
            except Exception as e:
                self.bot.error(f"Unexpected error during voice connect: {e}")
                return None

        # Only move if we're in a different channel than requested and the current channel is empty
        if (
            self.voice_client is not None
            and self.voice_client.is_connected()
            and self.voice_client.channel != voice_channel
        ):
            if (
                isinstance(self.voice_client.channel, discord.VoiceChannel)
                and len([m for m in self.voice_client.channel.members if not m.bot])
                == 0
            ):
                try:
                    await self.voice_client.move_to(voice_channel)
                except Exception as e:
                    self.bot.error(f"Failed to move to requested channel: {e}")

        return self.voice_client

    async def resume(self) -> None:
        """Resume playback."""
        if self.voice_client and self.voice_client.is_paused():
            self.voice_client.resume()
            self.status = AudioPlayerStatus.PLAYING

    async def pause(self) -> None:
        """Pause playback."""
        if self.voice_client and self.voice_client.is_playing():
            self.voice_client.pause()
            self.status = AudioPlayerStatus.PAUSED

    async def play(self, channel: discord.VoiceChannel) -> None:
        """Starts playback in the given voice channel."""
        # Check if we're already playing in the requested channel
        if (
            self.voice_client
            and self.voice_client.is_connected()
            and self.voice_client.channel == channel
            and self.status == AudioPlayerStatus.PLAYING
        ):
            self.bot.log("Already playing in the requested channel")
            return

        voice_client = await self.connect(channel)

        if voice_client is None or not voice_client.is_connected():
            self.bot.error("Failed to connect to voice channel")
            self.status = AudioPlayerStatus.STOPPED
            return

        self.voice_client = voice_client

        # If the player is already playing, do nothing.
        if self.status == AudioPlayerStatus.PLAYING:
            return

        # If the player is paused, just resume.
        if self.status == AudioPlayerStatus.PAUSED:
            if self.voice_client.is_connected():
                self.voice_client.resume()
                self.status = AudioPlayerStatus.PLAYING
            return

        # If there is no track, stop the player.
        if self.queue.current_track is None:
            self.status = AudioPlayerStatus.STOPPED
            return

        # Set the status to playing.
        self.status = AudioPlayerStatus.PLAYING

        # Get the audio source for the track.
        audio_source = await self.queue.current_track.audio_source(volume=self.volume)
        self.current_source = audio_source

        def next_track(err=None):
            if err:
                self.bot.error(f"During playback: {err}")
            # Set the status to stopped before moving on.
            self.status = AudioPlayerStatus.STOPPED
            self.current_source = None
            # Move on to the next track in the queue.
            self.queue.increment_position()
            # Only continue if we still have tracks and are connected
            if self.queue.current_track is not None:
                self.bot.loop.create_task(self.play(channel))

        # Begin playback.
        try:
            if self.voice_client.is_connected():
                self.voice_client.play(audio_source, after=next_track)
            else:
                self.bot.error("Voice client not connected when trying to play")
                self.status = AudioPlayerStatus.STOPPED
        except Exception as e:
            self.bot.error(f"Starting playback: {e}")
            self.status = AudioPlayerStatus.STOPPED
            self.current_source = None

    def set_volume(self, volume: float) -> float:
        """Set the player volume (0.0 to 1.0)."""
        self.volume = round(max(0.0, min(1.0, volume)), 2)
        if self.current_source:
            self.current_source.volume = self.volume

        return self.volume

    async def skip(self, count: int = 1) -> List[AudioTrack]:
        """Skip a number of tracks."""
        skipped_tracks = []
        if self.voice_client and (
            self.voice_client.is_playing() or self.voice_client.is_paused()
        ):
            for _ in range(count):
                if self.queue.current_track:
                    skipped_tracks.append(self.queue.current_track)
                    self.queue.increment_position()
                else:
                    break
            self.voice_client.stop()
        return skipped_tracks

    async def stop(self) -> None:
        """Clear the queue and stop playback."""
        self.queue.clear()
        if self.voice_client:
            self.bot.log(f"Disconnecting voice client: {self.voice_client.channel}")
            await self.voice_client.disconnect(force=True)
        self.status = AudioPlayerStatus.STOPPED
