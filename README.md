# MusicCreation

**Theme or Suno/Udio WAV → 3000×3000 cover, −12 LUFS 24-bit master, 16:9 and 9:16 videos, optional YouTube draft.**

An automation toolkit for independent music releases. The core is one command line tool; everything else is optional and off until you configure it.

## Quickstart (under 10 minutes)

### Docker

```bash
docker build -t musiccreation .
mkdir -p input output   # put your track in input/
docker run --rm --user "$(id -u):$(id -g)" \
  -v "$PWD/input:/app/input:ro" -v "$PWD/output:/app/output" \
  musiccreation --audio input/track.wav --genre "Phonk"
```

### Local Python 3.12 + ffmpeg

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

## Optional modules

| Module | Entry points | Needs |
|---|---|---|
| Ideas and prompt tuning | `generate_ideas.py`, `optimize_prompts.py` | AI key |
| YouTube audits and scheduling | `yt_*_audit.py`, `scheduled_posts_*.py` | YouTube OAuth |
| Social publishing | `buffer_spotify_relaunch.py`, `social_audit.py` | Buffer token |
| Google Drive sync | `drive_social_audit.py`, `drive_social_apply.py` | `RCLONE_CONF` |
| Gmail digest and curator outreach | `gmail_digest.py`, `send_curator_email.py`, `unsubscribe_service.py` | Gmail OAuth, private state |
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
python -m pytest -q
python3 scripts/pii_gate.py
```

Tests use mocks only: no real calls to YouTube, Gmail, Telegram, Buffer or AI providers.

## License

This project is licensed under the [GNU Affero General Public License v3.0](LICENSE) (`AGPL-3.0`).

If you use or modify this software to run a hosted or networked service, you must make the corresponding source code available under the same license. For closed-source or commercial licensing, please contact the repository owner.
