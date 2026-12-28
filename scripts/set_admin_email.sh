#!/usr/bin/env bash
# Define ADMIN_EMAIL no .env: o único administrador da plataforma (use_cases/auth.py).
# Serve para servidor Linux, macOS e WSL2. Só mexe nessa linha e mantém o resto do .env.
#   scripts/set_admin_email.sh                              # hugoreiis12@gmail.com, no .env da raiz
#   scripts/set_admin_email.sh outro@empresa.com            # outro e-mail
#   scripts/set_admin_email.sh outro@empresa.com /srv/meet-agent/.env
# Depois aplique (o restart não relê o .env):
#   docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d
set -euo pipefail

DEFAULT_EMAIL="hugoreiis12@gmail.com"
root="$(cd "$(dirname "$0")/.." && pwd)"
email="${1:-$DEFAULT_EMAIL}"
env_file="${2:-$root/.env}"

email="$(printf '%s' "$email" | tr '[:upper:]' '[:lower:]')"
if ! [[ "$email" =~ ^[^@[:space:]]+@[^@[:space:]]+\.[^@[:space:]]+$ ]]; then
  echo "E-mail inválido: $email" >&2
  exit 1
fi
if [[ ! -f "$env_file" ]]; then
  echo "$env_file não existe. Crie com: cp .env.example .env" >&2
  exit 1
fi

tmp="$(mktemp)"
trap 'rm -f "$tmp"' EXIT
awk -v value="ADMIN_EMAIL=$email" '
  /^ADMIN_EMAIL=/ { if (!done) { print value; done = 1 }; next }
  { print }
  END { if (!done) print value }
' "$env_file" > "$tmp"

# Regrava o mesmo arquivo (não troca o inode): dono e permissões, como chmod 600, continuam.
cat "$tmp" > "$env_file"
echo "Gravado em $env_file:"
grep '^ADMIN_EMAIL=' "$env_file"
