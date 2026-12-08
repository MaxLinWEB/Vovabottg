# Drop Hunter MD — bot Telegram pentru domenii `.md`

> **Ghid complet (flow, setări, modificări, troubleshooting): [`vovainstructions.md`](vovainstructions.md).**

Bot privat care urmărește domenii `.md` pe `whois.nic.md` și, când un nume devine
liber, îl rezervă automat pe contul tău nic.md — apoi te anunță pe Telegram cu
link de plată. Tu doar plătești în cele ~6 zile de rezervare.

## Ce face

- Trimiți numele în Telegram (`lucky`, `Mama Plus`, `laliga.md`) — fără fișier txt.
- Verifică `whois.nic.md` (port 43) la fiecare 5 minute; când un nume e aproape de
  drop (`expirare + 30 zile`), verifică la fiecare ~45 de secunde.
- Când numele se eliberează: alarmă repetată în Telegram + sunet/voce pe Mac,
  până apeși **✅ Am văzut**.
- Rezervă automat: se loghează pe nic.md cu `NIC_EMAIL`/`NIC_PASSWORD`, trece
  captcha, completează datele din profil (inclusiv IDNP), pune nameserverele
  `ns.ihostmd.net` și `ns.ihostmd.com`, apasă **Rezervare Domeniu** și îți trimite
  linkul de plată.
- Rezumat zilnic cu toată lista și data estimată a drop-ului.

## Pornire pe Mac (2 dublu-click-uri)

1. **Dublu-click pe `Porneste botul.command`.**
   - Mută proiectul în `~/DomainBot`.
   - Instalează Python + Playwright Chromium (1–3 minute, o singură dată).
   - Deschide `.env` în TextEdit.
2. Completează în `.env`:
   ```ini
   TELEGRAM_BOT_TOKEN=tokenul de la @BotFather
   ALLOWED_USER_IDS=id-ul tau numeric din Telegram
   CLAIM_ENABLED=true
   NIC_EMAIL=emailul tau de pe nic.md
   NIC_PASSWORD=parola ta de pe nic.md
   ```
   Salvează și apasă Enter în fereastra terminalului.
3. În Telegram trimite `/start`, apoi `/login`. Se deschide fereastra Chromium,
   se loghează singură și rezolvă captcha.
4. Trimite numele dorite. Gata — botul rulează 24/7 ca serviciu macOS.

Dacă macOS nu vrea să deschidă fișierul `.command` („unidentified developer”):
click dreapta → **Open** → **Open**.

> **Important:** ține Mac-ul conectat la încărcător peste noapte. Serviciul folosește
> `caffeinate`, dar pe baterie Mac-ul poate adormi și botul se oprește.

## Comenzi Telegram

| Comandă | Ce face |
|---|---|
| *(orice nume)* | verifică dacă e liber |
| `/watch name` | urmărește numele |
| `/unwatch name` | nu mai urmări |
| `/list` | lista urmărită + zile până la drop |
| `/login` | autentificare automată pe nic.md |
| `/status` | ești logat? e pornit auto-reserve? |
| `/debug` | diagnostic + screenshot cu browserul (pentru probleme de login) |
| `/reserve name` | rezervă acum, pe loc |
| `/start` / `/help` | ajutor |

## Setări importante din `.env`

| Variabilă | Default | Rol |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | obligatoriu | de la @BotFather |
| `ALLOWED_USER_IDS` | gol | ID-ul/ID-urile tale Telegram |
| `CLAIM_ENABLED` | `false` | pornește browserul (auto-login + auto-reserve) |
| `NIC_EMAIL` / `NIC_PASSWORD` | gol | contul nic.md |
| `CAPTCHA_PROVIDER` | `auto` | `auto` pe Mac; `2captcha`/`capsolver` pe server |
| `NIC_NAMESERVERS` | `ns.ihostmd.net,ns.ihostmd.com` | nameserverele puse la pasul 4 |
| `MAC_ALARM` | `true` | sunet + voce + aduce Chrome în față la drop |
| `CHECK_INTERVAL_SECONDS` | `300` | cât de des verifică lista |
| `FAST_CHECK_SECONDS` | `45` | verificare rapidă aproape de drop |
| `ALARM_INTERVAL_SECONDS` | `120` | cât de des repetă alarma |

Toate setările sunt explicate în `.env.example`.

## Dacă ceva nu merge

- **Log-uri live:** `tail -f ~/Library/Logs/domainbot.log`
- **Repornește:** `launchctl kickstart -k gui/$(id -u)/com.domainbot`
- **Oprește/dezinstalează:** `./deploy/uninstall-mac.sh`
- **Captcha nu trece automat:** în `.env` pune `CAPTCHA_PROVIDER=2captcha` și
  `CAPTCHA_API_KEY=...` (cont pe 2captcha.com).
- **Login nic.md eșuat:** verifică `NIC_EMAIL`/`NIC_PASSWORD`; trimite `/login`.
- **Vrei sesiune nic.md nouă:** creează fișierul `.reset-nic-profile` în
  `~/DomainBot` și rulează din nou `Porneste botul.command`.

## Actualizare cod

Trage ultima versiune (sau descarcă zip-ul) și dublu-click din nou pe
`Porneste botul.command`. `.env`, lista urmărită și sesiunea nic.md se păstrează.

## Pe server (Oracle Cloud, opțional)

Vezi secțiunea „Put it on Oracle Cloud” din [`README.md`](README.md). Pe server
folosește `CLAIM_HEADLESS=true`, `CAPTCHA_PROVIDER=2captcha` și `CAPTCHA_API_KEY`.
