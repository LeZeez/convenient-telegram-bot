# Convenient Telegram Bot

A personal AI agent that lives in a private Telegram chat. It can talk, see photos, search and read the web, run shell commands and edit files in a sandbox, send you files, and set reminders. It learns your tone and remembers facts about you in plain Markdown files you can read and edit.

It works with an OpenAI-compatible API (e.g., OpenAI, a local server, a proxy...).

## Features

- **Threads:** each Telegram topic is a separate conversation with its own history.
- **Vision:** see images (only). You can toggle it in Settings.
- **Files:** documents you send are saved to `workspace/uploads/`, where the model can open them. The model can send files back to you.
- **Web:** search (SearXNG, Exa, You.com or DuckDuckGo) and page fetching.
- **Shell and files:** commands run in a [bubblewrap](https://github.com/containers/bubblewrap) sandbox that can only write to `workspace/`.
- **Reminders:** "remind me at 6 to call mom". The bot repeats the reminder until you answer.
- **Memory and tone:** the model keeps notes in `workspace/prompts`, both `MEMORY.md` and `TONE.md`.
- **Settings panel:** a topic created on first login. Change the base URL, API key and model, list models, test vision, all from inside Telegram. All settings can be changed from `config.yaml` and `.env` however.

## Requirements

- Linux (the sandbox uses `bwrap`)
- Python 3.13 (the version it's tested on)
- `bubblewrap`: `sudo apt install bubblewrap`, or your distro's equivalent
- A Telegram bot token from [@BotFather](https://t.me/BotFather)
- An API key for an OpenAI-compatible endpoint

## Setup

```bash
./setup.sh
./run.sh
```

`setup.sh`:
- creates `.venv` and installs the packages,
- creates `.env` and asks for the required keys (leave the password empty to get a random one),
- checks that the sandbox can start.

It's safe to run again: it only asks for keys that are still empty.

### Manual setup
<details>
<summary>To set it up manually:</summary>

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp default/.env .env    # then fill it in (see below)
.venv/bin/python app.py
```

### .env

| Key | Required | What |
|---|---|---|
| `BOT_TOKEN` | yes | from @BotFather |
| `BOT_PASSWORD` | yes | what you type after `/login` |
| `API_KEY` | yes | your model provider's key (can also be changed later in Settings) |
| `SEARXNG_URL` | no | your SearXNG instance, e.g. `http://localhost:8080` |
| `EXA_API_KEY` | no | Exa search. Also uncomment its line in `requirements.txt` |
| `YOU_API_KEY` | no | You.com search. Also uncomment its line in `requirements.txt` |

Search uses the first provider that's set, in the order in the table. If none is set, it uses DuckDuckGo.

</details>

### First login

1. In @BotFather, open your bot's settings and turn on **Threaded Mode**.
2. Open a private chat with the bot and send `/login <your password>`.
3. The bot deletes the topic and creates two new ones:
   - **Settings:** the control panel. Messages you type here are only used to change settings, then deleted.
   - **Main:** start chatting here. You can create more topics; each is its own conversation.

Only the chat that logged in can use the bot. The login survives restarts.

## Commands

| Command | What |
|---|---|
| `/login <password>` | log in and create the Settings and Main topics |
| `/clear` | forget this topic's history |
| `/del_last_turn` | delete your last message and the bot's reply, from the chat and from memory |

If a reply fails, the error message has **Regenerate**, **Delete** and **Full Error** buttons.

## Configuration

Everything is in `config.yaml`, with a comment on each setting. It's created on first run if it's missing.

- **MAIN section** (model, base URL, tools on/off, reminders, prompts): read again on every message, no restart needed.
- **ADVANCED section** (paths, retries, timeouts, sandbox): read once at startup. Restart after changing.

Turn tools on or off under `tools`:

```yaml
tools:
  shell: true
  filesystem: true
  web_search: true
  web_fetch: true
  reminders: true
  send_document: true   # needs filesystem: true
```

## Prompts

On first run the three prompt files are copied from `default/` to `workspace/prompts/`:

| File | What |
|---|---|
| `MAIN.md` | the system prompt: role, tools, and the rules for memory and tone |
| `TONE.md` | how you talk. The model updates it as it learns |
| `MEMORY.md` | facts about you. The model updates it as it learns |

Edit the copies in `workspace/prompts/`, not the ones in `default/`. To start over, delete a file and restart, a fresh copy is made.

`MAIN.md` can use these placeholders: `{{fulltime}}`, `{{day}}`, `{{timezone}}`, `{{tonepth}}`, `{{memorypth}}`.

## Files the bot creates

| Path | What |
|---|---|
| `config.yaml` | settings (only if missing) |
| `workspace/` | the sandbox: everything the model can read and write |
| `workspace/prompts/` | your copies of the prompt files |
| `workspace/uploads/` | documents you send |
| `bot_data.pkl` | chat history, reminders, login. **Contains your conversations, including photos** |

Back up `bot_data.pkl` and `workspace/` if you care about them.

## AI usage
AI was used for bash scripts, yaml, boilerplate, debugging, and learning how Telegram API works

## Security notes

<img src="assets/opsec.jpeg" alt="drawing" width="200"/>


- The shell and file tools run in a bubblewrap sandbox: system folders are read-only and only `workspace/` is writable. `.env` is outside it, so the model can't read your keys.
- `shell.denied_commands` in `config.yaml` is a speed bump, not a wall. The sandbox is what actually protects your files.
- The sandbox still has internet access, and the model reads web pages, which may contain instructions meant for it. Don't keep anything in `workspace/` you wouldn't want leaked.
- Never load a `bot_data.pkl` from someone else: loading a pickle file can run code.
