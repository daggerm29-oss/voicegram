# Voicegram on Render

Voicegram sends Fish Audio voice notes from your Telegram account. A message or reply draft in the selected group becomes a voice note when Telegram syncs the draft.

## Use Saved Messages

1. Send `/start` in Telegram **Saved Messages**. Voicegram posts a numbered list of your groups there.
2. Send only the number beside the group you want, such as `5`.
3. Open that group. For a voice reply, tap **Reply** on the person's message first.
4. Type `.voice how are you //send`. Leave the chat **without pressing Send** so Telegram syncs the draft. Clear the draft after the voice note appears.
5. Send `/stop` in **Saved Messages** to stop watching. Use `/start` again to switch groups.

Send `/voices` in **Saved Messages** to see the active Fish Audio voice. Use `/voice 1` for the original Voicegram voice or `/voice 2` for Animated Valley Girl. You can switch while watching a group. The choice lasts until the service restarts, when it returns to the configured default.

The watcher starts paused after each process restart. A reply can target a message in the selected group. Forum topic drafts and cross-chat replies are skipped.

## Voice note audio

Voicegram trims leading silence and mixes in an audible layer of real recorded ambience after speech generation. It varies the section and volume and chooses a different recording on consecutive notes while the service is running. The mix ends with the voice note. If audio processing fails, Voicegram sends the original speech.

Ambience recordings, excerpted and level-adjusted, are available under [CC0](https://creativecommons.org/publicdomain/zero/1.0/).

- [Room Tone Small Apartment](https://freesound.org/people/artemditkovsky/sounds/860933/) by artemditkovsky
- [Rainy night at a crossroad](https://freesound.org/people/FrojeoStern/sounds/276875/) by FrojeoStern
- [CITY - 1](https://freesound.org/people/SamuelGremaud/sounds/460438/) by SamuelGremaud

## Sound effects

Write a marked draft such as `.voice Hello there. [claps] //send`. Fish Audio speaks the words, and ElevenLabs generates sound effects where the tags appear. Voicegram sends the combined result as one voice note.

Supported tags are `[clap]`, `[claps]`, `[shatter]`, `[boing]`, `[rimshot]`, and `[squeak]`. Use `[sfx: short description]` for a custom effect. Other delivery tags are passed to the speech provider.

In Render, set `ELEVENLABS_SFX_API_KEY` to a key with Sound Effects access, or enable Sound Effects on the existing `ELEVENLABS_API_KEY`. ElevenLabs bills its own credits for generated effects. Voicegram adds an `elevenlabs.io` caption to notes with effects by default. Set `VOICEGRAM_CREDIT=0` only if your use does not require attribution.

## Test from Windows Command Prompt

From the extracted folder, run:

```cmd
python -m pip install -r requirements.txt
python render_service.py --local
```

Enter your Telegram API ID, API hash, and Fish Audio API key at the prompts. This reuses the local Telegram login from the existing account script. Then send `/start` in Saved Messages. Stop the local watcher with **Ctrl+C** before using the hosted watcher so two copies do not respond to the same draft.

## Deploy with a Render Blueprint

Export a session as described below and push the extracted project files to a private GitHub repository. In the Render Dashboard, choose **New → Blueprint** and select the repository. The included `render.yaml` configures a Free Web Service and prompts for the four required environment values. Use the manual setup below if you prefer to configure the Web Service yourself.

## Deploy as a Render Web Service manually

1. From the extracted folder on your computer, run `python render_service.py --export-session`. Sign in to your Telegram account when prompted. This creates a fresh login for Render and prints its session string in your terminal. Copy it straight into the Render environment setting below. Keep the session string and login codes private.
2. Put the extracted project files in a GitHub repository. Keep all secret values out of the repository, including in commits, screenshots and deployment logs.
3. In the [Render Dashboard](https://dashboard.render.com/), choose **New → Web Service**, connect the repository, and use these values.

| Render setting | Value |
| --- | --- |
| Language | Python 3 |
| Build Command | `pip install -r requirements.txt` |
| Start Command | `python render_service.py` |
| Health Check Path | `/healthz` |
| Instances | 1 |

4. Add these values in the service's **Environment** settings before deploying.

| Name | Value |
| --- | --- |
| `TELEGRAM_API_ID` | Your Telegram app's API ID |
| `TELEGRAM_API_HASH` | Your Telegram app's API hash |
| `TELEGRAM_SESSION` | The session string printed by the export command |
| `FISH_AUDIO_API_KEY` | Your Fish Audio developer API key |
| `FISH_AUDIO_VOICE_ID` | Optional. Defaults to Animated Valley Girl (`1975e3ecb2194616b45f6169ae26039f`) |

Voicegram uses Fish Audio's `s3-pro-free` model. Delivery cues such as `[excited]` can be typed directly into the draft text. Existing deployments with only `ELEVENLABS_API_KEY` continue to use their ElevenLabs configuration until a Fish Audio key is saved and deployed.

5. Deploy. Once the logs show `Ready. Send /start in your Telegram Saved Messages.`, send `/start` in Telegram.

The public HTTP endpoint returns a generic health status. The controls run through your Telegram account in Saved Messages. The session string grants access to that account, so only deploy it to an environment you trust.

A free Render Web Service sleeps after 15 minutes without inbound web traffic. A Telegram message cannot wake the sleeping service. For testing, open your onrender.com URL to wake it, wait for the health response, then send `/start` and choose the group again. Choose a paid instance if you need the watcher to keep running without web traffic.

- [Render Web Services](https://render.com/docs/web-services)
- [Render free-instance limits](https://render.com/docs/free)
- [Telethon session files and session strings](https://docs.telethon.dev/en/stable/concepts/sessions.html)
- [Fish Audio S3 Pro](https://fish.audio/blog/fish-audio-s3-pro/)
