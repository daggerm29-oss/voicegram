"""Run Voicegram with Saved Messages controls locally or on Render."""

import argparse
import asyncio
from getpass import getpass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import signal
from threading import Thread
from time import time

from telethon import TelegramClient, events, utils
from telethon.errors import RPCError
from telethon.sessions import StringSession
from telethon.tl.types import UpdateDraftMessage

from voice_effects import SoundEffectError, render_with_effects
from voice_note_audio import mix_voice_note
from voicegram_account import (
    DEFAULT_VOICE_ID,
    FISH_VOICE_ID,
    credentials,
    parse_voice_draft,
    send_voice,
    synthesize,
    synthesize_fish,
)


FISH_VOICE_CHOICES = (
    ("Original Voicegram voice", "76a387ff855b4f6985c52c693206a572"),
    ("Animated Valley Girl", "1975e3ecb2194616b45f6169ae26039f"),
)


def require_env(name):
    value = os.getenv(name, "").strip()
    if not value:
        raise SystemExit(f"Set {name} in the service environment.")
    return value


class SavedMessagesWatcher:
    def __init__(self, client, owner_id, api_key, voice_id, credit, synthesize_audio):
        self.client = client
        self.owner_id = owner_id
        self.api_key = api_key
        self.voice_id = voice_id
        self.credit = credit
        self.synthesize_audio = synthesize_audio
        self.choices = []
        self.selected = None
        self.last_draft = None
        self.commands = asyncio.Lock()
        self.sending = asyncio.Lock()

    async def tell(self, text):
        await self.client.send_message("me", text, parse_mode=None)

    async def handle_voice_command(self, command):
        if self.synthesize_audio is not synthesize_fish:
            await self.tell("Voice switching is available when Voicegram uses Fish Audio.")
            return

        number = command.removeprefix("/voice ").strip()
        for index, (name, voice_id) in enumerate(FISH_VOICE_CHOICES, start=1):
            if number == str(index):
                self.voice_id = voice_id
                await self.tell(f"Voice set to {name}. This applies to your next voice notes.")
                return

        lines = ["Fish Audio voices:"]
        for index, (name, voice_id) in enumerate(FISH_VOICE_CHOICES, start=1):
            active = " (current)" if voice_id == self.voice_id else ""
            lines.append(f"{index}. {name}{active}")
        lines.append("Send /voice 1 or /voice 2 to switch.")
        await self.tell("\n".join(lines))

    async def handle_message(self, event):
        if event.chat_id != self.owner_id or event.sender_id != self.owner_id or event.fwd_from:
            return

        command = event.raw_text.strip().lower()
        is_number = command.isascii() and command.isdecimal()
        is_voice_command = command in {"/voice", "/voices"} or command.startswith("/voice ")
        if command not in {"/start", "/stop"} and not is_number and not is_voice_command:
            return

        async with self.commands:
            if is_voice_command:
                await self.handle_voice_command(command)
            elif command == "/stop":
                self.selected = None
                self.choices = []
                self.last_draft = None
                await self.tell("Voicegram stopped. Send /start to choose a group.")
            elif command == "/start":
                self.selected = None
                self.last_draft = None
                self.choices = [
                    dialog async for dialog in self.client.iter_dialogs(ignore_migrated=True)
                    if dialog.is_group
                ]
                if not self.choices:
                    await self.tell("No Telegram groups found.")
                    return

                page = "Send a group number to start watching:"
                for number, group in enumerate(self.choices, start=1):
                    name = " ".join(group.name.split())
                    line = f"\n{number}. {name}"
                    if len((page + line).encode("utf-16-le")) > 7600:
                        await self.tell(page)
                        page = "Group list continued:"
                    page += line
                await self.tell(page)
            elif self.choices and is_number:
                if len(command) > len(str(len(self.choices))) or not 1 <= int(command) <= len(self.choices):
                    await self.tell("Send a number from the group list.")
                    return
                self.selected = self.choices[int(command) - 1]
                self.choices = []
                self.last_draft = None
                await self.tell(
                    f"Watching {self.selected.name}. To send a voice note, type "
                    ".voice Your text //send in that group and switch chats without "
                    "pressing Send. Send /stop here to stop watching."
                )

    async def handle_draft(self, update):
        group = self.selected
        if group is None or utils.get_peer_id(update.peer) != group.id:
            return
        if getattr(update, "top_msg_id", None) or getattr(update, "saved_peer_id", None):
            return
        try:
            command = parse_voice_draft(update.draft)
        except ValueError as error:
            await self.tell(str(error))
            return

        if command is None:
            self.last_draft = None
            return
        if command == self.last_draft:
            return
        self.last_draft = command
        async with self.sending:
            if self.selected is not group or command != self.last_draft:
                return
            text, reply_to = command
            try:
                await send_voice(
                    self.client, group.input_entity, text, self.api_key, self.voice_id, self.credit,
                    reply_to=reply_to, should_send=lambda: self.selected is group,
                    synthesize_audio=self.synthesize_audio,
                )
            except (RuntimeError, RPCError, OSError) as error:
                if self.selected is group:
                    self.last_draft = None
                    if isinstance(error, RuntimeError):
                        print(f"Voicegram speech error: {error}", flush=True)
                    if isinstance(error, SoundEffectError):
                        await self.tell(str(error))
                    else:
                        await self.tell("Voicegram could not send the note. Check your speech API key, access, and group permissions.")


class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path not in {"/", "/healthz"}:
            self.send_error(404)
            return
        body = b"OK\n"
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


async def export_session():
    api_id, api_hash = credentials()
    async with TelegramClient(StringSession(), api_id, api_hash) as client:
        if (await client.get_me()).bot:
            raise SystemExit("Sign in with your personal Telegram account.")
        print("Copy the next line directly into TELEGRAM_SESSION on Render. Keep it private.")
        print(client.session.save())


async def check_voice(api_key, voice_id, synthesize_audio):
    expires = os.getenv("VOICEGRAM_PROBE_UNTIL", "")
    if not expires.isascii() or not expires.isdecimal() or len(expires) > 12:
        return
    if not 0 < int(expires) - time() <= 300:
        return
    try:
        if os.getenv("VOICEGRAM_PROBE_EFFECTS") == "1":
            effects_key = (os.getenv("ELEVENLABS_SFX_API_KEY") or os.getenv("ELEVENLABS_API_KEY") or "").strip()
            audio, has_effects = await asyncio.to_thread(
                render_with_effects, "Hello there. [claps]", api_key, voice_id, synthesize_audio, effects_key,
            )
            if not has_effects:
                raise RuntimeError("The sound effect test did not render an effect.")
            print("Voicegram API test: Fish speech and ElevenLabs sound effect assembled.", flush=True)
        else:
            audio = await asyncio.to_thread(synthesize_audio, "Hello.", api_key, voice_id)
        if not audio:
            raise RuntimeError("The speech API returned empty audio.")
    except RuntimeError as error:
        print(f"Voicegram API test: {error}", flush=True)
    else:
        mixed = await asyncio.to_thread(mix_voice_note, audio)
        if mixed != audio:
            print(f"Voicegram API test: generated and mixed {len(mixed)} audio bytes.", flush=True)
        else:
            print(f"Voicegram API test: generated {len(audio)} audio bytes; mix skipped.", flush=True)


def speech_settings(local):
    fish_key = os.getenv("FISH_AUDIO_API_KEY", "").strip()
    elevenlabs_key = os.getenv("ELEVENLABS_API_KEY", "").strip()
    if local and not fish_key and not elevenlabs_key:
        fish_key = getpass("Fish Audio API key: ").strip()

    if fish_key:
        voice_id = os.getenv("FISH_AUDIO_VOICE_ID") or FISH_VOICE_ID
        return fish_key, voice_id, False, synthesize_fish
    if elevenlabs_key:
        voice_id = os.getenv("ELEVENLABS_VOICE_ID") or DEFAULT_VOICE_ID
        credit = os.getenv("VOICEGRAM_CREDIT", "1") == "1"
        return elevenlabs_key, voice_id, credit, synthesize
    raise SystemExit("Set FISH_AUDIO_API_KEY to enable speech generation.")


async def serve(local):
    if local:
        api_id, api_hash = credentials()
        session_path = Path.home() / ".voicegram"
        session_path.mkdir(mode=0o700, exist_ok=True)
        session = str(session_path / "account")
    else:
        api_id = int(require_env("TELEGRAM_API_ID"))
        api_hash = require_env("TELEGRAM_API_HASH")
        session = StringSession(require_env("TELEGRAM_SESSION"))

    api_key, voice_id, credit, synthesize_audio = speech_settings(local)
    client = TelegramClient(session, api_id, api_hash)
    server = None
    server_thread = None
    try:
        if local:
            await client.start()
        else:
            await client.connect()
            if not await client.is_user_authorized():
                raise SystemExit("Telegram session expired. Export a new session locally and update TELEGRAM_SESSION.")

        me = await client.get_me()
        if me.bot:
            raise SystemExit("Voicegram needs a personal Telegram session.")

        watcher = SavedMessagesWatcher(client, me.id, api_key, voice_id, credit, synthesize_audio)
        client.add_event_handler(watcher.handle_message, events.NewMessage(chats=me.id))
        client.add_event_handler(watcher.handle_draft, events.Raw(UpdateDraftMessage))

        if not local:
            server = ThreadingHTTPServer(("0.0.0.0", int(os.getenv("PORT", "10000"))), HealthHandler)
            server_thread = Thread(target=server.serve_forever, daemon=True)
            server_thread.start()
            asyncio.get_running_loop().add_signal_handler(
                signal.SIGTERM, client.disconnect
            )
        provider = "Fish Audio" if synthesize_audio is synthesize_fish else "ElevenLabs"
        print(f"Voicegram speech provider: {provider}.", flush=True)
        print("Ready. Send /start in your Telegram Saved Messages.", flush=True)
        if not local:
            await check_voice(api_key, voice_id, synthesize_audio)
        await client.run_until_disconnected()
    finally:
        if server_thread is not None and server_thread.is_alive():
            await asyncio.to_thread(server.shutdown)
        if server is not None:
            server.server_close()
        await client.disconnect()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--local", action="store_true", help="Use a local Telegram login from Command Prompt")
    mode.add_argument("--export-session", action="store_true", help="Create a separate login for Render")
    args = parser.parse_args()
    try:
        asyncio.run(export_session() if args.export_session else serve(args.local))
    except (OSError, RPCError, ValueError) as error:
        raise SystemExit(f"Voicegram could not start: {type(error).__name__}. Check your configuration and Telegram connection.") from None
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
