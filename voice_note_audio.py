"""Trim leading dead air and mix recorded ambience into a voice note."""

import logging
from pathlib import Path
import random
from shutil import which
import subprocess

AMBIENCE_DIR = Path(__file__).resolve().parent / "ambience"
AMBIENCE_TRACKS = (AMBIENCE_DIR / "room.ogg", AMBIENCE_DIR / "rain.ogg")
LEADING_SILENCE_FILTER = (
    "silenceremove=start_periods=1:start_duration=0.02:"
    "start_threshold=-52dB:start_silence=0.025"
)


def mix_voice_note(audio):
    """Return a mixed MP3, or the original MP3 if processing fails."""
    try:
        try:
            from imageio_ffmpeg import get_ffmpeg_exe
        except ImportError:
            ffmpeg = which("ffmpeg")
            if ffmpeg is None:
                raise RuntimeError("FFmpeg is unavailable.") from None
        else:
            ffmpeg = get_ffmpeg_exe()

        track = random.choice(AMBIENCE_TRACKS)
        offset = random.uniform(0, 8)
        gain = random.uniform(-17, -12)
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
