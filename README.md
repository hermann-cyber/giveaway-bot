# Daily Giveaway Finder

Every morning at 7:00 AM Perth time this bot checks 24 giveaway, competition,
freebie and free-game sources (USA, UK, Canada, Australia and worldwide), throws
out scams, expired and already-seen ones, and sends you **one digest**.

It **does not enter** competitions for you (most competitions ban automatic
entries and would disqualify you). You click the links you like.

Each item shows: the link, the closing date (when the listing says it), and
which countries can enter. Giveaways you can enter from Australia or worldwide
appear first, under **Open to you**.

> Important: most USA sweepstakes are only for US residents. Winning one from
> Australia usually means the prize is forfeited. The digest labels each one so
> you can tell.

## One-time setup (about 10 minutes)

### 1. Put the bot on GitHub (free)
1. Make a free account at https://github.com (skip if you have one).
2. Create a new **private** repository called `giveaway-bot`.
3. Upload all the files in this folder (keep the `.github` and `data` folders).

### 2. Choose how you get the digest

**Option A: Email (Gmail)**
1. Your Google account needs 2-Step Verification on: https://myaccount.google.com/signinoptions/twosv
2. Make an "app password": https://myaccount.google.com/apppasswords
   (name it "giveaway bot", copy the 16-letter password).
3. In your GitHub repository: **Settings → Secrets and variables → Actions → New repository secret**. Add:
   - `EMAIL_USER` = your Gmail address
   - `EMAIL_PASSWORD` = the 16-letter app password
   - `EMAIL_TO` = where to send it (optional, defaults to EMAIL_USER)

**Option B: Telegram**
1. In Telegram, message **@BotFather**, send `/newbot`, follow the steps, copy the token.
2. Open your new bot and send it any message (e.g. "hi").
3. Add GitHub secret `TELEGRAM_BOT_TOKEN` = the token.
4. In `config.yaml` change `delivery: email` to `delivery: telegram`
   (or `email,telegram` for both).

### 3. Test it
In the repository go to **Actions → Daily giveaway digest → Run workflow**.
After a minute you should get your first digest. After that it runs by itself every day.

## Changing things
Edit `config.yaml` on GitHub (click the file, then the pencil icon):
- `home_countries` – where you can enter from
- `include_countries` / `include_types` – what to show
- `sources` – add or remove sites
- `block_words` – words that mark a scam

## Files
- `bot.py` – the bot
- `config.yaml` – settings and sources
- `data/seen.json` – memory of what's already been sent (so no repeats)
- `.github/workflows/daily.yml` – the daily schedule
- `test_bot.py` – self-test with sample data (`python test_bot.py`)
