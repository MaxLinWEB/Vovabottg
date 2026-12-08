# Vova Instructions — cum funcționează botul „Drop Hunter MD”

Ghidul complet pentru botul de domenii `.md`: ce face, cum circulă flow-ul,
ce poți schimba, unde sunt datele și cum repari dacă ceva nu merge.

> Pe scurt: îi scrii un nume în Telegram → botul îl urmărește pe `whois.nic.md`
> → când devine liber, se loghează singur pe nic.md, trece captcha, completează
> formularul cu datele tale și apasă **Rezervare Domeniu**. Tu doar plătești.

---

## 1. Flow-ul complet, pas cu pas

```
Telegram (tu)
   │  „usefs”, „mamaplus, laliga.md”
   ▼
Botul verifică whois.nic.md ──► liber?  da → butoane Get it / Auto-reserve
   │                                    nu → îl pune la watchlist
   ▼
Watchlist (SQLite) ──► sweep la fiecare CHECK_INTERVAL_SECONDS (300s)
   │
   ├─ domeniu aproape de drop (expirare + 30 zile, în ultimele NEAR_EXPIRY_DAYS)
   │     → verificare rapidă la fiecare FAST_CHECK_SECONDS (20s)
   │
   ├─ încă luat → nu face nimic (doar actualizează statusul)
   │
   └─ a devenit LIBER
         ├─ a doua verificare WHOIS (anti-fals-pozitiv)
         ├─ trimite alertă în Telegram + pornește alarma repetată
         └─ IMEDIAT (fără să aștepți buton):
               login automat nic.md (NIC_EMAIL / NIC_PASSWORD)
               → captcha automat
               → caută domeniul
               → completează pasul 1 (contacte + IDNP/IDNO)
               → pasul 2 facturare (copiază datele)
               → pasul 3 tehnic (copiază datele)
               → pasul 4 nameservere (NIC_NAMESERVERS)
               → captcha final
               → „Rezervare Domeniu”
               → îți trimite linkul de plată
```

După rezervare, domeniul e ținut în cont ~**6 zile**. Dacă nu plătești, expiră
și se eliberează din nou.

**Alarma** sună repetat (`ALARM_INTERVAL_SECONDS`) până apeși **✅ Am văzut**,
până domeniul e luat de altcineva, sau până trece `ALARM_MAX_MINUTES`
(0 = nu se oprește niciodată). Pe Mac mai sună și vocal, cu numele domeniului.

---

## 2. Comenzi Telegram

| Comandă | Ce face |
|---|---|
| *(orice nume)* | verifică dacă e liber; poți trimite mai multe: `unul, doi trei` |
| `/watch nume` | îl pune la urmărire |
| `/unwatch nume` | îl scoate din urmărire |
| `/list` | lista urmărită + zile până la drop estimat |
| `/login` | login automat pe nic.md (dacă sesiunea a căzut) |
| `/status` | e logat? e pornit auto-reserve? ce captcha folosește? |
| `/reserve nume` | rezervă acum, pe loc, fără să aștepți drop-ul |
| `/debug` | diagnostic + **screenshot** cu browserul + ultima eroare |
| `/start` / `/help` | ajutor |

Butoane în mesaje:
- **🛒 Get it** — deschide pagina de înregistrare nic.md
- **📋 Copy name** — copiază numele
- **👀 Watch** — pornește urmărirea
- **⚡ Auto-reserve** — rulează tot flow-ul acum
- **✅ Am văzut** — oprește alarma
- **💳 Pay** — linkul de plată după rezervare

---

## 3. Unde sunt fișierele

Totul rulează din:

```
~/DomainBot/
├── .env                      ← setările tale (NU se urcă pe GitHub)
├── domainbot/                ← codul botului
│   ├── bot.py                ← comenzi Telegram + alarme + auto-claim
│   ├── watcher.py            ← sweep-ul watchlist-ului, fast-check, alerte
│   ├── claim.py              ← browserul: login + formular + rezervare
│   ├── captcha.py            ← rezolvarea reCAPTCHA
│   ├── whois.py              ← interogarea whois.nic.md
│   ├── store.py              ← SQLite (watchlist + alarme)
│   └── config.py             ← citirea .env
├── data/
│   ├── domainbot.sqlite3     ← watchlist-ul și alarmele
│   └── nic-profile/          ← profilul Chromium (sesiunea nic.md)
├── deploy/                   ← scripturi de serviciu macOS
├── tests/                    ← teste
├── README.md / README.ro.md  ← descriere generală
└── vovainstructions.md       ← acest ghid
```

Log-uri:

```
~/Library/Logs/domainbot.log
```

Serviciul macOS:

```
~/Library/LaunchAgents/com.domainbot.plist
```

---

## 4. `.env` — toate setările

Fișierul e în `~/DomainBot/.env`. Format simplu `CHEIE=valoare`, fără spații.
După **orice** modificare, repornește serviciul (vezi secțiunea 6).

| Variabilă | Default | Ce face |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | obligatoriu | token de la @BotFather |
| `ALLOWED_USER_IDS` | gol | ID-ul tău numeric Telegram (poți pune mai multe, separate cu virgulă) |
| `CHECK_INTERVAL_SECONDS` | `300` | cât de des se verifică toată lista (minim 60) |
| `FAST_CHECK_SECONDS` | `20` | verificare rapidă când drop-ul e aproape (minim 20) |
| `NEAR_EXPIRY_DAYS` | `2` | cu câte zile înainte de drop începe verificarea rapidă |
| `ALARM_INTERVAL_SECONDS` | `30` | cât de des se repetă alarma (minim 30) |
| `ALARM_MAX_MINUTES` | `0` | după câte minute se oprește alarma (0 = niciodată) |
| `DIGEST_ENABLED` | `true` | rezumat zilnic |
| `DIGEST_HOUR` | `9` | ora rezumatului (0–23) |
| `CLAIM_ENABLED` | `true` | pornește browserul pentru auto-login + auto-rezervare |
| `CLAIM_AUTO` | `true` | rezervă automat la drop, fără să apeși nimic |
| `CLAIM_HEADLESS` | `false` | `false` pe Mac (fereastră vizibilă; captcha auto merge mai bine) |
| `CLAIM_PROFILE_DIR` | `data/nic-profile` | unde se ține sesiunea nic.md |
| `NIC_EMAIL` | gol | emailul contului nic.md |
| `NIC_PASSWORD` | gol | parola contului nic.md |
| `LOGIN_AUTO` | `true` | login automat cu datele de mai sus |
| `CAPTCHA_PROVIDER` | `auto` | `auto` pe Mac; `2captcha` / `capsolver` pe server; `none` = nu rezolvă (nu recomandat) |
| `CAPTCHA_API_KEY` | gol | cheia pentru 2captcha/capsolver |
| `CAPTCHA_TIMEOUT_SECONDS` | `120` | cât așteaptă un captcha rezolvat |
| `RESERVE_AUTO` | `true` | apasă singur „Rezervare Domeniu” |
| `NIC_NAMESERVERS` | `ns.ihostmd.net,ns.ihostmd.com` | nameserverele puse la pasul 4 (max 4) |
| `PROXY_URL` | gol | proxy pentru browser, dacă e nevoie |
| `MAC_ALARM` | `true` | sunet + voce + aduce Chrome în față la drop |
| `LOG_LEVEL` | `INFO` | cât de detaliat e log-ul |

Exemplu minim funcțional:

```ini
TELEGRAM_BOT_TOKEN=123456:AA...
ALLOWED_USER_IDS=961774640
CLAIM_ENABLED=true
CLAIM_AUTO=true
CAPTCHA_PROVIDER=auto
NIC_EMAIL=rocketseotools@gmail.com
NIC_PASSWORD=parola_ta
NIC_NAMESERVERS=ns.ihostmd.net,ns.ihostmd.com
```

> ⚠️ Nu pune ghilimele decât dacă parola conține spații. Nu pune spații în jurul
> lui `=`. `.env` nu se urcă pe GitHub (e în `.gitignore`).

---

## 5. Datele folosite la rezervare (profilul nic.md)

Botul **nu** are nevoie să-i dai numele, adresa, IDNP-ul etc. în `.env`.
Le ia din contul nic.md:

1. **Contacte** — butonul „Import din cont” din formular.
2. **Cod fiscal (IDNP/IDNO)** — îl citește automat din **Setări Cont**
   (`https://nic.md/ro/settings/`, câmpul `fiscal_code`) și îl completează,
   pentru că importul site-ului nu îl copiază.
3. **Nameservere** — din `NIC_NAMESERVERS` (implicit iHost MD).

Dacă schimbi datele personale/firma → modifică-le în **Setări Cont** pe nic.md;
botul le va folosi automat la următoarea rezervare.

Dacă vrei alte nameservere → schimbi `NIC_NAMESERVERS` în `.env` și repornești.
Botul rezolvă și IP-urile automat.

---

## 6. Serviciul pe macOS: start / stop / restart / log

Serviciul pornește la login și repornește dacă pică.

```bash
# Vezi dacă rulează
launchctl print gui/$(id -u)/com.domainbot | grep -E "state|pid"

# Restart după ce modifici .env sau codul
launchctl kickstart -k gui/$(id -u)/com.domainbot

# Oprește definitiv
launchctl bootout gui/$(id -u)/com.domainbot

# Pornește iar
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.domainbot.plist

# Log live
tail -f ~/Library/Logs/domainbot.log
```

Repornire completă cu scriptul:

```bash
cd ~/DomainBot && ./Porneste\ botul.command
```

> Ține Mac-ul **la încărcător** peste noapte. Serviciul folosește `caffeinate`,
> dar pe baterie Mac-ul poate adormi și botul se oprește.

---

## 7. Update de pe GitHub

```bash
cd ~/DomainBot
git pull --ff-only
launchctl kickstart -k gui/$(id -u)/com.domainbot
```

Sau dublu-click pe **`Porneste botul.command`** — face și pull-ul, și restartul.

`.env`, watchlist-ul (`data/`) și sesiunea nic.md (`data/nic-profile/`) se
păstrează la update.

---

## 8. Watchlist-ul și baza de date

Watchlist-ul stă în `data/domainbot.sqlite3`, tabelele `watches` și `alarms`.
Nu trebuie să-l atingi manual — folosește comenzile Telegram.

Dacă vrei totuși să vezi ce e acolo:

```bash
sqlite3 ~/DomainBot/data/domainbot.sqlite3 \
  "select domain,status,state,expires,checked_at from watches;"
```

Câmpuri:
- `status` — `taken` / `free`
- `state` — starea la nic.md (`OK`, `RedemptionPeriod`, …)
- `expires` — data expirării (`YYYY-MM-DD`)
- `checked_at` — ultima verificare (UTC)

Drop estimat = `expires + 30 zile` (perioada de grație `.md`).

---

## 9. Cum modifici codul (dacă vrei să te joci)

### Timpi și comportament
Cel mai simplu: schimbi în `.env` și repornești. Nu trebuie să atingi codul.

### Texte / mesaje Telegram
`domainbot/bot.py`:
- `HELP` — textul de la `/start`
- `PREPARE_MESSAGES` — mesajele după rezervare
- `alarm_rows`, `free_rows` — butoanele

### Logica de urmărire
`domainbot/watcher.py`:
- `GRACE_DAYS = 30` — perioada de grație
- `alert_text()` — ce mesaj se trimite la schimbare
- `hot_domains()` — ce intră pe verificare rapidă

### Browserul / formularul
`domainbot/claim.py`:
- `LOGIN`, `MY_DOMAINS`, `DOMAIN_CHECK`, `SETTINGS` — URL-urile
- `IMPORT_PROFILE`, `IMPORT_ADMIN_BILLING`, `IMPORT_ADMIN_TECHNICAL` — butoanele de import
- `STEP_*` — pașii wizardului
- `DEFAULT_NAMESERVERS` — nameserverele implicite
- `_fill_fiscal()` — completarea IDNP/IDNO
- `_fill_nameservers()` — completarea NS + IP
- `_solve_captcha()` — captcha

### Captcha
`domainbot/captcha.py`:
- `_solve_auto()` — click pe bifă (reCAPTCHA Enterprise)
- `_twocaptcha()` / `_capsolver()` — servicii API

### WHOIS
`domainbot/whois.py`:
- `_STATE`, `_EXPIRES` — regexurile de parsare
- `parse()` — interpretarea răspunsului

După modificări:

```bash
cd ~/DomainBot
.venv/bin/python -m unittest discover -s tests -t .
launchctl kickstart -k gui/$(id -u)/com.domainbot
```

---

## 10. Testare

```bash
cd ~/DomainBot
.venv/bin/python -m unittest discover -s tests -t .
```

Toate testele trebuie să zică `OK`. Testele acoperă: WHOIS, watchlist,
alarme, comenzile Telegram, auto-claim la free, captcha, flow-ul de rezervare.

Un test manual rapid, fără să rezervi:
- `/status` → trebuie **logged in ✅**
- `/debug` → screenshot cu browserul
- trimite un domeniu liber → apare **⚡ Auto-reserve**
- `/reserve nume` → rezervă (atenție: chiar rezervă, îl ține ~6 zile)

---

## 11. Troubleshooting

### „Nu răspunde la comenzi”
1. Verifică `ALLOWED_USER_IDS` — trebuie să conțină ID-ul tău numeric.
2. Trimite `/start`; dacă îți răspunde cu ID-ul, pune-l în `.env` și repornește.
3. Verifică serviciul: `launchctl print gui/$(id -u)/com.domainbot`.

### „Nu se loghează / câmpurile rămân goale”
- Rulează `/debug` → vezi screenshot + eroarea.
- Verifică `NIC_EMAIL` / `NIC_PASSWORD` în `.env`.
- `CAPTCHA_PROVIDER` trebuie să fie `auto`.
- Repornește după modificări.

### „Captcha nu trece”
- Pe Mac ține `CLAIM_HEADLESS=false` și `CAPTCHA_PROVIDER=auto`.
- Dacă Google tot dă challenge cu imagini: fă cont pe 2captcha.com, pune
  `CAPTCHA_PROVIDER=2captcha` și `CAPTCHA_API_KEY=...`.

### „Sesiunea nic.md e stricată / vreau login curat”
```bash
cd ~/DomainBot
launchctl bootout gui/$(id -u)/com.domainbot
rm -rf data/nic-profile
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.domainbot.plist
```
Sau creează fișierul `.reset-nic-profile` și rulează `Porneste botul.command`.

### „WHOIS nu răspunde”
Botul anunță singur dacă `whois.nic.md` nu răspunde 3 sweep-uri la rând.
Verifică internetul; nu e nevoie de VPN.

### „Browserul a rămas deschis / profile locked”
Oprește serviciul, așteaptă 3–5 secunde să se închidă Chromium, apoi pornește iar.

### „Vreau să văd ce face în timp real”
```bash
tail -f ~/Library/Logs/domainbot.log
```
Linii utile: `sweep`, `alert`, `claim: auto-login ok`, `claim: reserved`.

---

## 12. Limitări & note

- Botul **nu plătește** factura. Rezervarea e ținută ~6 zile; plata o faci tu.
- Un singur browser/sesiune nic.md per instanță (nu rula două instanțe pe același
  `data/nic-profile`).
- Sesiunea nic.md poate cădea; botul se re-loghează automat la fiecare ~4 minute.
- `whois.nic.md` e sursa adevărului pentru disponibilitate; site-ul poate avea
  întârzieri de câteva secunde.
- Nu urca pe GitHub `.env`, `data/` sau `data/nic-profile/` (sunt în `.gitignore`).
- Nu rula `git add -f .env`.
- Domeniul de test `dropcheckowvpnn.md` (dacă apare în cont) e doar test —
  nu-l plăti, expiră singur în ~6 zile.

---

## 13. Fișierul `.command` de pornire

`Porneste botul.command`:
1. copiază proiectul în `~/DomainBot` (dacă nu e deja acolo);
2. creează/deschide `.env` dacă lipsesc tokenul sau datele nic.md;
3. creează `.venv` și instalează pachetele + Chromium (prima dată);
4. instalează/repornește serviciul macOS.

Dacă macOS zice „unidentified developer”: click dreapta → **Open** → **Open**.

---

## 14. Rezumat rapid (copy-paste)

```bash
# stare
launchctl print gui/$(id -u)/com.domainbot | grep -E "state|pid"

# restart după modificări
launchctl kickstart -k gui/$(id -u)/com.domainbot

# log live
tail -f ~/Library/Logs/domainbot.log

# update cod
cd ~/DomainBot && git pull --ff-only && launchctl kickstart -k gui/$(id -u)/com.domainbot

# teste
cd ~/DomainBot && .venv/bin/python -m unittest discover -s tests -t .
```

În Telegram: `/status`, `/login`, `/list`, `/debug`, `/watch nume`, `/reserve nume`.

---

*Ultima actualizare: 8 decembrie 2026.*
