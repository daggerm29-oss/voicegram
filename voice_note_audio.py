"""Trim leading dead air and mix recorded ambience into a voice note."""

import logging
from pathlib import Path
import random
from shutil import which
import subprocess
from threading import Lock

AMBIENCE_DIR = Path(__file__).resolve().parent / "ambience"
AMBIENCE_TRACKS = tuple(AMBIENCE_DIR / f"{name}.ogg" for name in ("room", "rain", "street"))
_track_lock = Lock()
_previous_track = None
LEADING_SILENCE_FILTER = (
    "silenceremove=start_periods=1:start_duration=0.02:"
    "start_threshold=-52dB:start_silence=0.025"
)


def pick_ambience():
    global _previous_track
    with _track_lock:
        track = random.choice([candidate for candidate in AMBIENCE_TRACKS if candidate != _previous_track])
        _previous_track = track
        return track


def ffmpeg_executable():
    try:
        from imageio_ffmpeg import get_ffmpeg_exe
    except ImportError:
        ffmpeg = which("ffmpeg")
        if ffmpeg is None:
            raise RuntimeError("FFmpeg is unavailable.") from None
        return ffmpeg
    return get_ffmpeg_exe()


def mix_voice_note(audio):
    """Return a mixed MP3, or the original MP3 if processing fails."""
    try:
        ffmpeg = ffmpeg_executable()
        track = pick_ambience()
        offset = random.uniform(0, 8)
        gain = random.uniform(-7, -3)
        filters = (
            f"[0:a]{LEADING_SILENCE_FILTER},aresample=24000,"
            "aformat=channel_layouts=mono[voice];"
            f"[1:a]aresample=24000,aformat=channel_layouts=mono,"
            f"volume={gain:.2f}dB,afade=t=in:d=0.015[ambience];"
            "[voice][ambience]amix=inputs=2:duration=first:normalize=0,"
            "alimiter=limit=0.94:level=false:latency=true[mix]"
        )
        result = subprocess.run(
            [
                ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin",
                "-f", "mp3", "-i", "pipe:0",
                "-stream_loop", "-1", "-ss", f"{offset:.3f}", "-i", str(track),
                "-filter_complex", filters, "-map", "[mix]",
                "-c:a", "libmp3lame", "-b:a", "64k", "-f", "mp3", "pipe:1",
            ],
            input=audio,
            capture_output=True,
            check=True,
            timeout=20,
        )
        if len(result.stdout) < 512:
            raise RuntimeError("FFmpeg returned no usable audio.")
        return result.stdout
    except (OSError, RuntimeError, subprocess.SubprocessError) as error:
        logging.getLogger(__name__).warning(
            "Voicegram audio mix skipped (%s); using the original speech.",
            type(error).__name__,
        )
        return audio
