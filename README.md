# .md domain checker bot

A private Telegram bot that tells you whether a `.md` domain is free, keeps
watching names for you, and — fully automated — logs into your nic.md account,
reserves the name when it frees up, and messages you a pay link.

It asks nic.md's public WHOIS server (`whois.nic.md`, port 43) to check names,
the same registry data the site uses, so checking never touches your account.
The reservation itself (auto-login + auto-reserve) drives a real Chromium via
Playwright and handles the site's reCAPTCHA automatically — see
[Fully automatic login + reserve](#fully-automatic-login--reserve).

## Quick start (Mac, two double-clicks)

1. Double-click **`Porneste botul.command`**. The first time it copies the
   project to `~/DomainBot`, installs Python packages and Playwright Chromium
   (1–3 minutes), then opens `.env` in TextEdit.
2. Fill in `TELEGRAM_BOT_TOKEN`, `ALLOWED_USER_IDS` (your numeric Telegram ID),
   `NIC_EMAIL`, `NIC_PASSWORD`, set `CLAIM_ENABLED=true`, save, and press Enter
   in the terminal window.
3. The bot is now a macOS service (starts on login, restarts if it crashes).
   Send `/start`, then `/login` in Telegram: a Chromium window opens, logs into
   nic.md and solves the captcha by itself.
4. Send a name (`maximecommerce`, `some name, another`). The bot watches it and,
   when it drops, reserves it on your account with your profile contacts and
   nameservers — then sends you the pay link.

If macOS refuses to open the `.command` ("unidentified developer"), right-click
it → **Open** → **Open** once. Romanian step-by-step: [`README.ro.md`](README.ro.md).

## How to use it

Just send it a name, e.g. `maximecommerce`. No command needed. Several at once
work too (`shop1, shop2 shop3`), and `example.md`, `www.example.md` or
`https://example.md/page` all mean the same name. Up to 25 names per message.

- **Free** → **⚡ Auto-reserve** logs into nic.md, fills the form, solves the
  captcha and presses **Rezervare Domeniu** itself, then sends you a **💳 Pay**
  link. **🛒 Get it** / **📋 Copy name** still work if you'd rather do it by hand.
- **Taken** → **👀 Watch** re-checks it every 5 min and messages you when it
  frees up, then reserves it automatically for you to pay.

When a watched name **frees up**, the bot doesn't just message once — it keeps an
**🔔 alarm** pinging you every couple of minutes until you tap **✅ Am văzut**, so
an overnight drop actually wakes you. As a name nears its expected free date
(expiry + ~30 days) it switches to **fast checks** (every ~45 s) so you hear about
the drop within a minute. Once a day it also sends a **summary** of your whole
watchlist with days-to-free. `/list` shows the same, with the countdown per name.

## Fully automatic login + reserve

With `CLAIM_ENABLED=true` the bot keeps a real Chromium running and does the
whole nic.md dance for you:

1. **Logs in** with `NIC_EMAIL` / `NIC_PASSWORD` (solving the login reCAPTCHA).
   The browser profile in `CLAIM_PROFILE_DIR` keeps you logged in across
   restarts, and a keep-alive job logs back in if the session ever drops.
2. Checks the name, fills the four-step reservation wizard (imports your
   profile contacts, ticks the terms, copies billing/technical, and writes the
   nameservers from `NIC_NAMESERVERS` — default `ns.ihostmd.net,ns.ihostmd.com`).
3. **Solves the last reCAPTCHA and presses «Rezervare Domeniu»**, so the domain
   is held in your name (~6 days), and sends you the **💳 Pay** link.
4. You only pay. `/status` tells you if it's logged in; `/reserve name` runs the
   whole thing on demand; `/login` forces a fresh auto-login.

**Captcha** (`CAPTCHA_PROVIDER`):

| Value | How it works | When to use |
|---|---|---|
| `auto` (default) | Wide, real Chromium usually ticks "I'm not a robot" itself | On the Mac (headful) |
| `2captcha` / `capsolver` | Send sitekey + URL to the service, inject the token | On a headless server, or if `auto` gets stuck on the image grid |
| `none` | Stop before the captcha, you solve it | If you don't want any automation of it |

On a server, set `CLAIM_HEADLESS=true`, `CAPTCHA_PROVIDER=2captcha` and
`CAPTCHA_API_KEY=…`. A `PROXY_URL` is supported for the browser if nic.md is
picky about your IP.

**Staying logged in on a phone:** the 💳 Pay and 🛒 Get it links open in
Telegram's in-app browser, which doesn't share your normal browser's session.
Turn that off in Telegram's settings (Chat Settings → In-App Browser) so links
open in Safari/Chrome.

Before it says a watched name is **available**, it asks WHOIS a second time.
"Available" means the registry has no record of the name. The registry's
own rules decide what you can actually register.

Only the Telegram user IDs in `ALLOWED_USER_IDS` can use it. Anyone else who
sends `/start` gets their own user ID back and nothing more.

## Run it on your Mac (24/7)

This is the simplest setup, and the only one that supports the nic.md auto-fill
(it needs a real desktop browser you log into). The bot runs as a background
service that starts when you log in, restarts if it crashes, and keeps the Mac
awake while it runs.

**1. Make the Telegram bot.** In Telegram, open @BotFather, send `/newbot`, copy
the token.

**2. Set up the project** (in this folder):

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m playwright install chromium
```

```bash
cp .env.example .env
```

Put the token in `TELEGRAM_BOT_TOKEN` and your Telegram user ID in
`ALLOWED_USER_IDS` (don't know it? leave it empty, start the bot once, send it
`/start`, it replies with your ID). For full automation set `CLAIM_ENABLED=true`,
`NIC_EMAIL`, `NIC_PASSWORD` (and leave `CAPTCHA_PROVIDER=auto` on the Mac).

**3. Install the service:**

```bash
./deploy/install-mac.sh
```

That's it — the bot now runs 24/7. With `CLAIM_ENABLED=true` a Chromium window
opens; it logs into nic.md by itself and answers the captcha, so you don't have
to touch it. If `auto` ever gets stuck on the image grid, set
`CAPTCHA_PROVIDER=2captcha` + `CAPTCHA_API_KEY`.

- **Keep the Mac plugged in overnight.** The service keeps it awake with
  `caffeinate`, but that only holds the system awake on AC power — on battery the
  Mac can still sleep and pause the bot.
- Logs: `~/Library/Logs/domainbot.log` (`tail -f` it to watch).
- Restart: `launchctl kickstart -k gui/$(id -u)/com.domainbot`
- Stop/remove: `./deploy/uninstall-mac.sh` (your watchlist and nic.md login are kept).
- Update the code: edit files, then run the kickstart command above to reload it.

## Put it on Oracle Cloud (free, 24/7)

This is an alternative to the Mac service above, and it can also run the full
auto-login + auto-reserve, because a headless server has no window to log into.
The catch is the captcha: on a server use `CAPTCHA_PROVIDER=2captcha` (or
`capsolver`) with a `CAPTCHA_API_KEY`, and set `CLAIM_HEADLESS=true`. For
watch-and-alert only, leave `CLAIM_ENABLED=false`.

**1. Make the Telegram bot.** In Telegram, open @BotFather, send `/newbot`,
and copy the token it gives you.

**2. Make the server.** In the Oracle Cloud console: Compute → Instances →
Create instance.
- Image: **Canonical Ubuntu 24.04**
- Shape: **VM.Standard.E2.1.Micro** (Always Free) or **VM.Standard.A1.Flex**
  with 1 OCPU / 6 GB (also Always Free)
- Add your SSH public key (or let Oracle generate one and download it)
- No ports to open: the bot only makes outgoing connections.

Note the instance's public IP.

**3. Fill in the settings** on your Mac, in this folder:

```bash
cp .env.example .env
```

Put the BotFather token in `TELEGRAM_BOT_TOKEN`. If you don't know your
Telegram user ID, leave `ALLOWED_USER_IDS` empty for now.

**4. Upload and install** (replace `IP`; add `-i path/to/key` if Oracle gave
you a key file):

```bash
rsync -av --exclude venv --exclude .venv --exclude data --exclude __pycache__ ./ ubuntu@IP:~/domainbot/
```

```bash
ssh ubuntu@IP 'cd ~/domainbot && sudo ./deploy/install.sh'
```

The installer sets up Python, a locked-down `domainbot` system user and a
systemd service that starts on boot and restarts if it crashes. It copies
`.env` to `/etc/domainbot.env` (readable by root only).

**5. Allow yourself.** If you left `ALLOWED_USER_IDS` empty, send `/start`
to your bot. It replies with your ID. Then:

```bash
ssh ubuntu@IP
sudo nano /etc/domainbot.env        # ALLOWED_USER_IDS=<your id>
sudo systemctl restart domainbot
```

Send `/start` again and you'll get the command list.

## Running it

```bash
sudo journalctl -u domainbot -f          # live logs
sudo systemctl restart domainbot         # restart
sudo systemctl status domainbot          # is it up?
```

Every sweep logs one line like `sweep: 4 domains, 0 alerts, 0 errors, 0.2s`.
If WHOIS stops answering for 3 sweeps in a row, the bot messages you once,
and again when it's back.

**Update the code:** re-run the `rsync` and `install.sh` commands from
step 4. Your settings in `/etc/domainbot.env` and your watchlist in
`/var/lib/domainbot/` are kept.

**Oracle idle rule:** Oracle says it may reclaim Always Free instances that
stay under 20% CPU and network for 7 days, and a small bot like this one stays
far below that. Its docs don't say that upgrading the account to Pay As You
Go exempts you (you're still not charged for Always Free resources). If it
ever happens, check the Instances page: a stopped instance can be started
again, and the bot comes back by itself with its watchlist. If the instance
is gone, redo steps 2 to 4.

## Settings (`.env` on the Mac, `/etc/domainbot.env` on Oracle)

| Variable | Default | |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | required | from @BotFather |
| `ALLOWED_USER_IDS` | empty | comma-separated Telegram user IDs |
| `CHECK_INTERVAL_SECONDS` | `300` | how often watched names are re-checked (min 60) |
| `ALARM_INTERVAL_SECONDS` | `120` | seconds between freed-up reminders (min 30) |
| `ALARM_MAX_MINUTES` | `120` | stop reminding after this long (0 = never) |
| `FAST_CHECK_SECONDS` | `45` | re-check interval for names about to free up (min 20) |
| `NEAR_EXPIRY_DAYS` | `2` | start fast checks this many days before the expected free date |
| `DIGEST_ENABLED` | `true` | send a daily watchlist summary |
| `DIGEST_HOUR` | `9` | local hour (0-23) to send the summary |
| `CLAIM_ENABLED` | `false` | run the browser: auto-login + auto-reserve |
| `CLAIM_AUTO` | `true` | reserve the moment a name frees up (vs. only on tap/`/reserve`) |
| `CLAIM_HEADLESS` | `false` | `true` on a server (needs an API captcha provider) |
| `CLAIM_PROFILE_DIR` | `data/nic-profile` | where the logged-in browser profile is kept |
| `NIC_EMAIL` | empty | your nic.md login email |
| `NIC_PASSWORD` | empty | your nic.md password |
| `LOGIN_AUTO` | `true` | log in with the credentials above automatically |
| `CAPTCHA_PROVIDER` | `auto` | `auto`, `2captcha`, `capsolver`, or `none` |
| `CAPTCHA_API_KEY` | empty | key for 2captcha/capsolver |
| `CAPTCHA_TIMEOUT_SECONDS` | `120` | how long to wait for a token |
| `RESERVE_AUTO` | `true` | press «Rezervare Domeniu» itself once the captcha is solved |
| `PROXY_URL` | empty | optional browser proxy, `http://user:pass@host:port` |
| `NIC_NAMESERVERS` | `ns.ihostmd.net,ns.ihostmd.com` | nameservers written on wizard step 4 (max 4, comma-separated) |
| `MAC_ALARM` | `true` | Mac only: sound + spoken name + bring Chrome forward when a name frees up |
| `LOG_LEVEL` | `INFO` | |

## Developing

Needs Python 3.10+.

```bash
python3.11 -m venv .venv && .venv/bin/pip install -r requirements.txt
```

```bash
.venv/bin/python -m unittest discover -s tests -t .
```

Run locally (uses `./data/` for the watchlist):

```bash
set -a && . ./.env && set +a && .venv/bin/python -m domainbot
```
