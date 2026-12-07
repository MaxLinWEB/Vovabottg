#!/bin/bash
# Dublu-click: trimite codul botului pe https://github.com/MaxLinWEB/Vovabottg (branch main).
# Secretele (.env, data/, .venv) NU se trimit — sunt în .gitignore.
cd "$(dirname "$0")"
REMOTE="https://github.com/MaxLinWEB/Vovabottg.git"

if ! command -v git >/dev/null; then
  echo "❌ git nu e instalat. Rulează: xcode-select --install"; read -p "Enter..."; exit 1
fi

[ -d .git ] || git init -q -b main
git remote get-url origin >/dev/null 2>&1 && git remote set-url origin "$REMOTE" || git remote add origin "$REMOTE"
grep -qxF '*.command.local' .gitignore 2>/dev/null || true

git add -A
# Plasă de siguranță: niciun secret în commit
if git diff --cached --name-only | grep -E '(^|/)\.env$|^data/|\.sqlite3$|nic-profile|\.venv/' ; then
  echo "❌ Fișiere secrete în commit (vezi mai sus). Opresc."; git reset -q; read -p "Enter..."; exit 1
fi
if git diff --cached --quiet; then
  echo "ℹ️ Nimic nou de trimis."
else
  git commit -q -m "Drop Hunter MD bot: watch .md drops, auto-fill nic.md form, Mac alarm

- login check fixed (header 'Contul Meu' is not proof of login)
- nameservers from NIC_NAMESERVERS filled on step 4
- louder Mac alarm (sound + voice + bring Chrome to front)
- macOS launcher that runs the service from ~/DomainBot

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01Q5jXxMBGNgFih8TXYP5itc" && echo "✅ Commit făcut."
fi

echo "⏳ Trimit pe GitHub (dacă cere login: user = MaxLinWEB, parola = un Personal Access Token)..."
if git push -u origin main; then
  echo "✅ Gata: https://github.com/MaxLinWEB/Vovabottg"
else
  echo
  echo "❌ Push-ul a eșuat. Cauze uzuale:"
  echo "   • repository-ul are deja commit-uri (ex. README) → spune-mi și le unim"
  echo "   • lipsește autentificarea → folosește un token de pe github.com/settings/tokens"
fi
read -p "Enter pentru a închide..."
