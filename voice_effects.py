"""Build a voice note from speech and explicitly requested sound effects."""

import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from voice_note_audio import ffmpeg_executable

EFFECTS = {
    "clap": ("Two quick natural hand claps, close by, no speech or music.", 0.8),
    "claps": ("Two quick natural hand claps, close by, no speech or music.", 0.8),
    "shatter": ("A single glass tumbler shattering on a hard floor, no speech or music.", 1.2),
    "boing": ("One playful cartoon spring boing with a quick wobbling decay.", 0.8),
    "rimshot": ("A short comedy drum rimshot, two drum hits and one cymbal hit.", 0.9),
    "squeak": ("One short, funny rubber toy squeak, no speech or music.", 0.6),
}
BRACKET_TAG = re.compile(r"\[([^\[\]\r\n]+)\]")


class SoundEffectError(RuntimeError):
    """Sound effects could not be generated or assembled."""


def sound_effect_parts(text):
    """Yield text and effect prompts in the order entered by the user."""
    cursor = 0
    for match in BRACKET_TAG.finditer(text):
        tag = match[1].strip()
        effect = EFFECTS.get(tag.casefold())
        if effect is None and tag.casefold().startswith("sfx:"):
            description = tag[4:].strip()
            if description:
                effect = (description, 1.2)
        if effect is None:
            continue
        speech = text[cursor:match.start()].strip()
        if speech:
            yield False, speech, None
        yield True, *effect
        cursor = match.end()
    speech = text[cursor:].strip()
    if speech:
        yield False, speech, None


def generate_effect(api_key, prompt, duration):
    request = Request(
        "https://api.elevenlabs.io/v1/sound-generation?output_format=mp3_44100_128",
        data=json.dumps({
            "text": prompt,
            "duration_seconds": duration,
            "model_id": "eleven_text_to_sound_v2",
        }, ensure_ascii=False).encode("utf-8"),
        headers={"xi-api-key": api_key, "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=45) as response:
            content_type = response.headers.get_content_type()
            audio = response.read()
    except HTTPError as error:
        status = error.code
        error.close()
        if status in {401, 403}:
            hint = " Check that the ElevenLabs API key is valid and allows Sound Effects."
        elif status == 402:
            hint = " Check your ElevenLabs balance and Sound Effects access."
        else:
            hint = ""
        raise SoundEffectError(f"ElevenLabs Sound Effects returned HTTP {status}.{hint}") from None
    except (URLError, TimeoutError):
        raise SoundEffectError("Could not reach ElevenLabs Sound Effects.") from None

    if not audio or content_type == "application/json" or content_type.startswith("text/"):
        raise SoundEffectError("ElevenLabs returned no sound effect audio.")
    return audio


def join_clips(clips):
    """Join decoded speech/effect clips into one MP3 without MP3 splice gaps."""
    with TemporaryDirectory(prefix="voicegram-sfx-") as folder:
        inputs = []
        filters = []
        for index, (is_effect, audio) in enumerate(clips):
            path = Path(folder) / f"{index}.mp3"
            path.write_bytes(audio)
            inputs.extend(("-i", str(path)))
            gain = ",volume=-6dB" if is_effect else ""
            filters.append(f"[{index}:a]aformat=sample_rates=24000:channel_layouts=mono{gain}[a{index}]")
        labels = "".join(f"[a{index}]" for index in range(len(clips)))
        filters.append(f"{labels}concat=n={len(clips)}:v=0:a=1[out]")
        try:
            result = subprocess.run(
                [
                    ffmpeg_executable(), "-hide_banner", "-loglevel", "error", "-nostdin",
                    *inputs, "-filter_complex", ";".join(filters), "-map", "[out]",
                    "-c:a", "libmp3lame", "-b:a", "64k", "-f", "mp3", "pipe:1",
                ],
                capture_output=True,
                check=True,
                timeout=20,
            )
        except (OSError, RuntimeError, subprocess.SubprocessError):
            raise SoundEffectError("Could not join the speech and sound effects.") from None
        if not result.stdout:
            raise SoundEffectError("The assembled sound effect clip was empty.")
        return result.stdout


def render_with_effects(text, speech_key, voice_id, synthesize_speech, effects_key):
    parts = list(sound_effect_parts(text))
    if not any(is_effect for is_effect, _, _ in parts):
        return synthesize_speech(text, speech_key, voice_id), False
    if not effects_key:
        raise SoundEffectError("Set an ElevenLabs key with Sound Effects access to use effect tags.")

    clips = []
    for is_effect, words, duration in parts:
        if is_effect:
            audio = generate_effect(effects_key, words, duration)
        else:
            audio = synthesize_speech(words, speech_key, voice_id)
        clips.append((is_effect, audio))
    return join_clips(clips), True
