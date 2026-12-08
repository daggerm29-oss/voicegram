"""Send an ElevenLabs voice note from your own Telegram account.

Install: python -m pip install "telethon>=1.40,<2" hachoir
Test:    python voicegram_account.py
Send:    python voicegram_account.py --chat @username
Chats:   python voicegram_account.py --list-chats
Drafts:  python voicegram_account.py --watch-drafts --chat @username
Group:   python voicegram_account.py --choose-group --watch-drafts
Later:   python voicegram_account.py --watch-drafts

In draft mode, type .voice Your text //send in the selected chat, then
switch away from that chat without pressing Send. The voice note goes
out when Telegram syncs the draft. Clear the draft after the note arrives.
To reply in a group, select Reply on the person's message before typing.

The script prompts for the Telegram app credentials and ElevenLabs API key.
You can also set TELEGRAM_API_ID, TELEGRAM_API_HASH, and ELEVENLABS_API_KEY
in your local environment. First run includes a Telegram sign-in. Keep the
resulting session file in ~/.voicegram private.
"""

import argparse
import asyncio
from getpass import getpass
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from telethon import TelegramClient, events, utils
from telethon.errors import RPCError
from telethon.tl import types

from voice_effects import render_with_effects
from voice_note_audio import mix_voice_note

DEFAULT_VOICE_ID = "m7GHBtY0UEqljrKQw2JH"  # Aisha - Sweet Girlfriend
MODEL_ID = "eleven_v4"
FISH_VOICE_ID = "1975e3ecb2194616b45f6169ae26039f"
FISH_MODEL = "s3-pro-free"


def credentials():
    api_id = os.getenv("TELEGRAM_API_ID") or input("Telegram API ID: ")
    api_hash = os.getenv("TELEGRAM_API_HASH") or getpass("Telegram API hash: ")
    api_id, api_hash = api_id.strip(), api_hash.strip()
    if not api_id.isdecimal() or not api_hash:
        raise SystemExit("Enter the API ID and API hash from my.telegram.org.")
    return int(api_id), api_hash


def synthesize(text, api_key, voice_id):
    request = Request(
        f"https://api.elevenlabs.io/v1/text-to-speech/{quote(voice_id, safe='')}"
        "?output_format=mp3_44100_128",
        data=json.dumps({"text": text, "model_id": MODEL_ID}).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Accept": "audio/mpeg",
            "xi-api-key": api_key,
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=30) as response:
            return response.read()
    except HTTPError as error:
        provider_status = ""
        try:
            detail = json.loads(error.read(8192)).get("detail")
            if isinstance(detail, dict):
                status = detail.get("status") or detail.get("code")
                allowed = (
                    "invalid_api_key", "unauthorized", "missing_permissions",
                    "voice_not_found", "voice_not_available", "quota_exceeded",
                    "paid_plan_required", "paid_plan_required_for_voice",
                    "only_for_paid_users", "free_users_not_allowed",
                    "detected_unusual_activity", "model_not_found", "invalid_model_id",
                )
                if status in allowed:
                    provider_status = f", {status}"
        except (ValueError, OSError, AttributeError):
            pass
        finally:
            error.close()
        raise RuntimeError(f"ElevenLabs generation failed (HTTP {error.code}{provider_status}).") from None
    except (URLError, TimeoutError):
        raise RuntimeError("Could not reach ElevenLabs. Check your connection.") from None


def synthesize_fish(text, api_key, voice_id):
    request = Request(
        "https://api.fish.audio/v1/tts",
        data=json.dumps(
            {"text": text, "reference_id": voice_id, "format": "mp3"},
            ensure_ascii=False,
        ).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "model": FISH_MODEL,
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=90) as response:
            content_type = response.headers.get_content_type()
            audio = response.read()
    except HTTPError as error:
        error.close()
        raise RuntimeError(f"Fish Audio generation failed (HTTP {error.code}).") from None
    except (URLError, TimeoutError):
        raise RuntimeError("Could not reach Fish Audio or the request timed out.") from None

    if not audio or content_type == "application/json" or content_type.startswith("text/"):
        raise RuntimeError("Fish Audio returned no MP3 audio.")
    return audio


async def send_voice(
    client, peer, text, api_key, voice_id, credit, *,
    reply_to=None, should_send=None, synthesize_audio=synthesize,
):
    effects_key = (os.getenv("ELEVENLABS_SFX_API_KEY") or os.getenv("ELEVENLABS_API_KEY") or "").strip()
    audio, has_effects = await asyncio.to_thread(
        render_with_effects, text, api_key, voice_id, synthesize_audio, effects_key,
    )
    if should_send is not None and not should_send():
        return
    audio = await asyncio.to_thread(mix_voice_note, audio)
    if should_send is not None and not should_send():
        return
    credit = credit or (has_effects and os.getenv("VOICEGRAM_CREDIT", "1") == "1")
    with TemporaryDirectory(prefix="voicegram-") as directory:
        clip = Path(directory) / "voice.mp3"
        clip.write_bytes(audio)
        await client.send_file(
            peer,
            str(clip),
            voice_note=True,
            caption="elevenlabs.io" if credit else "",
            reply_to=reply_to,
            clear_draft=False,
        )
    print("Voice note sent.", flush=True)


def parse_voice_draft(draft):
    message = getattr(draft, "message", "").strip()
    if not message.startswith(".voice ") or not message.endswith(" //send"):
        return None
    text = message[len(".voice "):-len(" //send")].strip()
    if not text:
        return None

    reply = getattr(draft, "reply_to", None)
    reply_to = getattr(reply, "reply_to_msg_id", None)
    if reply is not None and (
        reply_to is None or getattr(reply, "reply_to_peer_id", None) is not None
    ):
        raise ValueError("Select Reply on a message in the selected chat.")
    return text, reply_to


async def watch_drafts(client, peer, api_key, voice_id, credit):
    if isinstance(peer, types.InputPeerSelf):
        peer_id = (await client.get_me()).id
    else:
        peer_id = utils.get_peer_id(peer)
    last_command = None
    send_lock = asyncio.Lock()

    @client.on(events.Raw(types.UpdateDraftMessage))
    async def convert_draft(update):
        nonlocal last_command
        if utils.get_peer_id(update.peer) != peer_id:
            return
        if getattr(update, "top_msg_id", None) or getattr(update, "saved_peer_id", None):
            return

        try:
            command = parse_voice_draft(update.draft)
        except ValueError as error:
            print(error, flush=True)
            return
        if command is None:
            last_command = None
            return
        if command == last_command:
            return
        last_command = command
        text, reply_to = command

        async with send_lock:
            if command != last_command:
                return
            try:
                await send_voice(client, peer, text, api_key, voice_id, credit, reply_to=reply_to)
            except (RuntimeError, RPCError, OSError) as error:
                print(f"Voice note failed. Edit the draft to retry. {error}", flush=True)

    print("In the selected chat, type .voice Your text //send and switch chats without pressing Send.", flush=True)
    await client.run_until_disconnected()


async def choose_group(client, settings_path):
    groups = [dialog async for dialog in client.iter_dialogs() if dialog.is_group]
    if not groups:
        raise SystemExit("No Telegram groups found.")
    for number, group in enumerate(groups, start=1):
        print(f"{number}. {group.name}")

    try:
        number = int(input("Group number: "))
    except ValueError:
        raise SystemExit("Enter a number from the group list.") from None
    if not 1 <= number <= len(groups):
        raise SystemExit("Enter a number from the group list.")

    group = groups[number - 1]
    settings = {"id": group.id, "name": group.name}
    with TemporaryDirectory(dir=settings_path.parent) as directory:
        temporary_path = Path(directory) / settings_path.name
        temporary_path.write_text(json.dumps(settings), encoding="utf-8")
        temporary_path.replace(settings_path)
    print(f"Saved draft group: {group.name}", flush=True)
    return settings


async def run(args):
    api_id, api_hash = credentials()
    session_dir = Path.home() / ".voicegram"
    session_dir.mkdir(mode=0o700, exist_ok=True)
    settings_path = session_dir / "draft_group.json"
    client = TelegramClient(str(session_dir / "account"), api_id, api_hash)

    try:
        await client.start()
        if args.list_chats:
            async for dialog in client.iter_dialogs():
                print(f"{dialog.id:<16} {dialog.name}")
            return

        group = None
        if args.choose_group:
            group = await choose_group(client, settings_path)
            if not args.watch_drafts:
                return
        elif args.watch_drafts and args.chat is None and settings_path.exists():
            group = json.loads(settings_path.read_text(encoding="utf-8"))

        target = args.chat or "me"
        if group is not None:
            target = group["id"]
            print(f"Watching drafts in {group['name']}.", flush=True)
        elif target.lstrip("-").isdecimal():
            target = int(target)

        try:
            peer = await client.get_input_entity(target)
        except ValueError:
            raise SystemExit(
                "Chat not found. Run with --choose-group or use --chat with a valid username or ID."
            ) from None

        if not args.watch_drafts:
            text = input("Text to speak: ").strip()
            if not text:
                raise SystemExit("Enter some text to speak.")

        api_key = (os.getenv("ELEVENLABS_API_KEY") or getpass("ElevenLabs API key: ")).strip()
        if not api_key:
            raise SystemExit("Enter your ElevenLabs API key.")

        voice_id = os.getenv("ELEVENLABS_VOICE_ID") or DEFAULT_VOICE_ID
        if args.watch_drafts:
            await watch_drafts(client, peer, api_key, voice_id, args.credit)
        else:
            await send_voice(client, peer, text, api_key, voice_id, args.credit)
    finally:
        await client.disconnect()


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    destination = parser.add_mutually_exclusive_group()
    destination.add_argument("--chat", help="Telegram @username or chat ID")
    destination.add_argument("--choose-group", action="store_true", help="Choose and remember a group for draft mode")
    destination.add_argument("--list-chats", action="store_true", help="Show chat IDs and names")
    parser.add_argument("--watch-drafts", action="store_true", help="Convert marked drafts in the selected chat")
    parser.add_argument("--credit", action="store_true", help="Add an elevenlabs.io credit caption")
    try:
        asyncio.run(run(parser.parse_args()))
    except RPCError as error:
        raise SystemExit(f"Telegram error: {error}") from None
    except RuntimeError as error:
        raise SystemExit(str(error)) from None
    except (OSError, json.JSONDecodeError) as error:
        raise SystemExit(f"Could not load or save Voicegram files: {error}") from None
    except KeyboardInterrupt:
        raise SystemExit(130) from None


if __name__ == "__main__":
    main()
