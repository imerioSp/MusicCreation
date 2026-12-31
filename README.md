# MusicCreation

**Turn a Suno/Udio WAV (or a text theme) into a release-ready package: −12 LUFS 24-bit master, 3000×3000 cover, 16:9 and 9:16 promo videos, thumbnails, and an optional private YouTube draft.**

One command. Runs locally with Python 3.12 or Docker. No API key needed when you start from your own audio.

[![License: AGPL v3](https://img.shields.io/badge/License-AGPL_v3-blue.svg)](LICENSE)
[![Python 3.12](https://img.shields.io/badge/python-3.12-3776AB.svg?logo=python&logoColor=white)](https://www.python.org/)
[![Docker](https://img.shields.io/badge/docker-ready-2496ED.svg?logo=docker&logoColor=white)](Dockerfile)
[![CI](https://github.com/imerioSp/MusicCreation/actions/workflows/tests.yml/badge.svg)](https://github.com/imerioSp/MusicCreation/actions/workflows/tests.yml)
[![Ko-fi](https://img.shields.io/badge/Ko--fi-support-FF5E5B.svg?logo=ko-fi&logoColor=white)](https://ko-fi.com/imeriosp)

## Why MusicCreation

AI music tools give you a song. Publishing it still means mastering the loudness,
making a distributor-sized cover, rendering a YouTube video, a vertical TikTok/Shorts
cut and thumbnails. MusicCreation does that in one local command.

- **Master**: two-pass loudness normalization to −12 LUFS, 24-bit PCM WAV.
- **Cover**: 3000×3000 JPG, from your image or generated/drawn locally.
- **Videos**: 16:9 visualizer, 9:16 vertical video and an 18-second 9:16 hook clip.
- **Thumbnails**: 16:9 and 9:16.
- **Optional**: upload the videos to YouTube as a private draft (never scheduled).
- **Optional**: start from a text theme and let AI generate the song (needs an API key).

Everything else in this repository (YouTube audits, social scheduling, Telegram bot, web dashboard) is optional and stays off until you configure it.

## How it works

```mermaid
flowchart LR
    A["Text theme<br/>(needs GOOGLE_API_KEY)"] --> G["Song generation<br/>(AI provider)"]
    B["Your WAV/MP3<br/>(Suno, Udio, DAW)"] --> M
    G --> M["Master<br/>−12 LUFS · 24-bit WAV"]
    C["Optional cover PNG/JPG"] --> K
    M --> K["Cover 3000×3000"]
    K --> V["Videos<br/>16:9 · 9:16 · 18s hook"]
    M --> V
    K --> T["Thumbnails<br/>16:9 · 9:16"]
    V --> Y["Optional private<br/>YouTube draft"]
```

## Quickstart (under 10 minutes)

### Try it without an API key

#### Docker

```bash
docker build -t musiccreation .
mkdir -p input output   # put your track in input/
docker run --rm --user "$(id -u):$(id -g)" \
  -v "$PWD/input:/app/input:ro" -v "$PWD/output:/app/output" \
  musiccreation --audio input/track.wav --genre "Phonk"
```

#### Local Python 3.12 + ffmpeg

```bash
python3.12 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\Activate.ps1
pip install -r requirements.txt
python main.py --audio track.wav --genre "Phonk"
```

No API key is needed for `--audio`. In `output/` you get:

| File | Content |
|---|---|
| `*_studio_24bit.wav` | 24-bit PCM master, −12 LUFS integrated |
| `*_cover.jpg` | 3000×3000 cover |
| `*_youtube_16x9.mp4` | 16:9 visualizer video |
| `*_tiktok_9x16.mp4`, `*_short_18s_9x16.mp4` | vertical videos |
| `*_thumb_16x9.jpg`, `*_thumb_9x16.jpg` | thumbnails |

### Options

```bash
python main.py --audio track.mp3 --cover art.png --title "My Track" --genre "House"
python main.py --audio track.wav --upload          # private YouTube draft, never scheduled
python main.py "a night drive in the rain" --genre "Synthwave"   # theme → song (needs GOOGLE_API_KEY)
```

- `--cover` takes PNG or JPG and is center-cropped to a square. Without it, a cover is generated with the image model if `GOOGLE_API_KEY` is set, otherwise a simple title card is drawn locally.
- `--upload` needs `YT_CLIENT_ID`, `YT_CLIENT_SECRET` and a channel refresh token.
- The theme flow calls paid or quota-limited AI services; check your provider's pricing and terms, and make sure you hold the rights to anything you publish.

Copy `.env.example` to `.env` and fill only what you use. With Docker pass it with `--env-file .env`.

## AI models and cost estimates

For text, the router tries **OpenRouter Free**, then **OpenCode Zen Free**, and only then Gemini. The default Gemini text model is `gemini-3.1-flash-lite`; set `GEMINI_TEXT_MODEL` to override it. Cover images and music keep their dedicated models (`gemini-3.1-flash-lite-image` and `lyria-3.5`). See [AI models and pricing](docs/CONFIGURAZIONE.md#modelli-ai-e-tariffe).

## Optional modules

| Module | Entry points | Needs |
|---|---|---|
| Ideas and prompt tuning | `generate_ideas.py`, `optimize_prompts.py` | AI key |
| YouTube audits and scheduling | `yt_*_audit.py`, `scheduled_posts_*.py` | YouTube OAuth |
| Social publishing | `buffer_spotify_relaunch.py`, `social_audit.py` | Buffer token |
| Google Drive sync | `drive_social_audit.py`, `drive_social_apply.py` | `RCLONE_CONF` |
| Telegram control bot | `vercel_bot/` | Vercel, Telegram bot, KV |
| Web dashboard | `web/` | Node.js, PostgreSQL |
| AI code review | `opencode_reviewer.py`, `pr_merge_watcher.py` | model key, merge allowlist |

## Channels

Two neutral profiles, `channel_a` (primary) and `channel_b`. Set names and aliases with `CHANNELS_CONFIG` (see `channels.example.json`).

## Running the automations on GitHub Actions

1. Fork the repository. Workflows that touch state or accounts stay disabled until you set the repository variable `ENABLE_AUTOMATION_WORKFLOWS=true`.
2. Create a **private** repository for runtime state and set `STATE_REPO` (variable) and `STATE_REPO_TOKEN` (secret).
3. Add the secrets of the modules you use. Automatic PR merge and automatic apply are off by default.

Full variable list: [`docs/CONFIGURAZIONE.md`](docs/CONFIGURAZIONE.md). Security policy: [`SECURITY.md`](SECURITY.md).

## Development

```bash
pip install -r requirements.txt -r requirements-test.txt flask ruff==0.17.7
ruff check .
python -m unittest discover -s tests -t .
python3 scripts/pii_gate.py
```

Tests use mocks only: no real calls to YouTube, Telegram, Buffer or AI providers.

## FAQ

- **Do I need a Suno or Udio account?** No. Any WAV/MP3 works; Suno/Udio exports are a typical input.
- **Do I need API keys?** Not for `--audio`. Keys are needed for theme→song, AI covers and YouTube upload.
- **Does it publish anything automatically?** No. `--upload` creates a private YouTube draft only.
- **Can I use it commercially?** Yes, under AGPL-3.0; closed-source embedding requires a commercial license.
- **Who owns the output?** You do, subject to the terms of the tools you used to create the audio.

## License, commercial use and support

MusicCreation is free software under the [GNU AGPL-3.0](LICENSE). You can use, study,
modify and share it under that license. If you run a modified version as a network
service, the AGPL requires you to offer its source code to the users of that service.

**Commercial license.** If you want to embed MusicCreation in a closed-source product
or hosted service without the AGPL obligations, a separate commercial license is
available. Ask in [GitHub Discussions](https://github.com/imerioSp/MusicCreation/discussions).

**Support the project.** If MusicCreation saves you time, you can
[buy me a coffee on Ko-fi](https://ko-fi.com/imeriosp). Bug reports and ideas are welcome in Issues.
