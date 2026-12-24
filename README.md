# Untangled Life: daily briefing

This system reads new items from Google Classroom, Gmail, WhatsApp Web, Messenger, Facebook birthdays and the websites you choose. An LLM summarises them, and the briefing goes to your own Telegram chat.

**It is read-only.** It never sends, replies, reacts, marks as read, deletes or edits anything on those platforms. WhatsApp and Messenger are read **from the chat list only**. Opening a chat would mark it read, so it never opens one. That also means you see the last-message preview per chat, not the full thread.

It writes to exactly two places, both private to you:
- your Telegram chat (through your own bot)
- your primary Google Calendar (deadline events)

## Files

| File | Purpose |
|---|---|
| `main.py` | entry point: `--dry-run`, `--once`, `--serve`, `--weekly`, `--birthdays`, `--google-login`, `--browser-login` |
| `config.yaml` | sources on/off, schedule, important keywords, browser, LLM models |
| `.env` | `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `OPENAI_BASE_URL`, `OPENAI_API_KEY`, `GOOGLE_CREDENTIALS` |
| `db.py` | SQLite (`briefing.db`): seen items + full-text search, state, website list |
| `browser.py` | starts Playwright's Chromium with the dedicated profile |
| `fetchers/*.py` | one per source. Page selectors sit in the `SEL` dict at the top of each file |
| `summarise.py` | LLM prompts (briefing, Q&A, weekly review) |
| `telegram_send.py` | Bot API send and polling |
| `bot.py` | Telegram commands and questions (only your chat id gets answers) |
| `gauth.py` | Google OAuth (Classroom read-only, Gmail read-only, Calendar events) |

## Setup

### 1. Python
```sh
uv sync            # creates .venv from pyproject.toml + uv.lock (brew install uv)
uv run playwright install chromium --no-shell   # the browser; run again after upgrading playwright
cp .env.example .env                            # then fill it in as you go
```

### 2. Telegram bot
This is already done: the bot is `@untangled_life_briefing_bot` and its token is in `.env`.

To redo it, message @BotFather and send `/newbot`. Put the token in `.env` as `TELEGRAM_BOT_TOKEN=...`. Then press **Start** in a chat with the bot. A bot cannot message you until you have started it.

Put your chat id in `.env` as `TELEGRAM_CHAT_ID=...`. The bot only answers that chat.

### 3. Google APIs (Classroom, Gmail, Calendar)
This is already done in GCP project `untangled-life-516418`:
- The APIs are enabled.
- The OAuth consent screen is External, in Testing mode, with you as a test user.
- A Desktop OAuth client was created and saved as `credentials.json`.

To redo it:
1. In the Cloud Console, go to **APIs & Services** and enable *Google Classroom API*, *Gmail API* and *Google Calendar API*.
2. Go to **Google Auth Platform → Branding** and choose *External*.
3. Under **Audience → Test users**, add every Google account you'll sign in with.
4. Under **Clients → Create client**, choose *Desktop app*. Download the JSON as `credentials.json`.

Then sign in once (a browser opens):
```sh
uv run main.py --google-login            # saves token_main.json
```
If Classroom is on a different Google account (for example a school account):
1. Add that account as a test user.
2. Run `main.py --google-login school`.
3. Set `google.classroom_account: school` in `config.yaml`.

> Testing-mode apps get refresh tokens that **expire after 7 days**. When that happens, the briefing says "please log in again to Google…". Re-run `--google-login`. To stop this, publish the app in **Audience → Publish app**. As the only user you can skip verification, but Google will show an "unverified app" warning on sign-in.

### 4. Browser
Runs use Playwright's own Chromium, headless, with a dedicated profile in `browser-profile/`. Your everyday browser is never touched. Log in once, and again whenever a login expires:
```sh
uv run main.py --browser-login
```
A window opens with WhatsApp (scan the QR code), Messenger and Facebook (log in to both; they are separate logins). Wait for your chats and birthdays to appear, then press Enter in the terminal. Scheduled runs wait until you do.

Set `browser.headless: false` in `config.yaml` to watch runs in a window.

### 5. LLM
`summarise.py` uses the OpenAI-compatible server in `.env` (`OPENAI_BASE_URL`). On macOS the launchd job starts `claude-openai-proxy` along with `main.py --serve` and stops it when `main.py` exits; point `OPENAI_BASE_URL` at it. Set the models in `config.yaml → llm`. `auto` means the first model the server lists. If the LLM is down, the briefing still goes out as a raw list.

### 6. Test
```sh
uv run main.py --dry-run   # prints the briefing; sends nothing, marks nothing as reported
uv run main.py --once      # prints, then sends to Telegram
```

## RUET meal token check
At each time in `dining.check_times` (18:00 and 21:00 by default) the bot signs in to students.ruet.ac.bd. It reads the "Daily Meal Summary" table and pings you only if tomorrow's date has no row. It only reads the page and never touches Buy, Transfer or Recharge.

Add your login to `.env`:
```
RUET_EMAIL=your-roll@student.ruet.ac.bd
RUET_PASSWORD=...
```
Test it with `uv run main.py --meal` (prints only), or send `/meal` in Telegram.

## Facebook birthdays
Each briefing opens facebook.com/events/birthdays and lists the friends whose birthday is today. A friend shows up once, in the first briefing of the day. It only reads the page and never posts a wish. Your Facebook account language must be English, because the section headings are matched by their text.

Test it with `uv run main.py --birthdays` (prints only). Turn it off with `sources.birthdays: false` in `config.yaml`.

## Telegram commands
```
/brief                                  run a briefing now
/meal                                   is tomorrow's meal token bought?
/birthday                               whose birthday is today on Facebook?
/sites                                  list websites
/addsite URL                            report changes in the briefing
/addsite URL watch [CSS selector]       instant alert (old vs new) when the page / that part changes
/rmsite URL
/important  /addimportant WORD  /rmimportant WORD
anything else                           a question, e.g. "what did my teacher say about the exam?"
```
Questions are answered from everything stored: messages, emails, Classroom posts and site changes. Answers cite the source and date.

## Schedule and robustness
`main.py --serve` is one long-running process that handles everything:
- **Briefings** at `schedule.briefing_times` (08:00 and 20:00, Asia/Dhaka).
- **Catch-up.** A briefing runs right away if a slot was missed, or if the last one is older than `catchup_hours` (12). Because the service starts at login, this covers "the computer was off".
- **No double runs.** Every fetch takes a file lock (`.run.lock`), and a second `--serve` exits immediately.
- **Important-person pings.** Every 30 minutes it re-reads the WhatsApp and Messenger chat lists. A new unread chat whose name matches a keyword (`notice`, `ma`, `baba`) gets an instant ping. Matching is whole-word, so "Mahir" does not match "ma".
- **Deadline radar.** Every hour it fetches Classroom and adds new deadlines to Google Calendar. A stable event id means no duplicates, and a changed due date updates the event. A Telegram reminder goes out 24 hours before each deadline.
- **Watched URLs.** Checked every `watch_interval_minutes`.
- **Weekly review.** Sunday at 20:00.
- **Expired logins.** These show up in the briefing as "please log in again to X". A separate Telegram warning goes out at most once a day.

### macOS (launchd): start at login and restart if it crashes
```sh
cp launchd/com.untangled-life.briefing.plist ~/Library/LaunchAgents/
launchctl load ~/Library/LaunchAgents/com.untangled-life.briefing.plist
# stop:  launchctl unload ~/Library/LaunchAgents/com.untangled-life.briefing.plist
```
Wake from sleep before the morning briefing (`pmset repeat` holds only one wake time; the catch-up covers the evening run):
```sh
sudo pmset repeat wakeorpoweron MTWRFSU 07:58:00
```

### Windows (Task Scheduler)
Create a task that runs `uv run main.py --serve`, with "Start in" set to this folder.
- **Triggers:** *At log on*, plus *Daily 07:58*.
- **Conditions:** tick **Wake the computer to run this task**. Also run `powercfg /waketimers` once to check wake timers are allowed.
- **Settings:** "If the task is already running: Do not start a new instance". The app's own lock blocks double runs too.

### Linux (cron or systemd)
```
@reboot cd /path/to/untangled-life && uv run main.py --serve >> logs/cron.log 2>&1
```
To wake from suspend: `sudo rtcwake -m no -t $(date -d 'tomorrow 07:58' +%s)`. Alternatively, use a systemd timer with `WakeSystem=true`.

## When a site changes its layout
Each fetcher keeps its selectors in `SEL` at the top of the file. They prefer roles and aria-labels over class names. Run `--dry-run` and check `logs/briefing.log`.
