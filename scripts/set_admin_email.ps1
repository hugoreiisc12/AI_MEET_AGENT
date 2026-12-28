# Define ADMIN_EMAIL no .env: o único administrador da plataforma (use_cases/auth.py).
# Para Windows (PowerShell 5.1 ou 7). Só mexe nessa linha e preserva as quebras de linha do arquivo.
#   scripts\set_admin_email.ps1                             # hugoreiis12@gmail.com, no .env da raiz
#   scripts\set_admin_email.ps1 -Email outro@empresa.com    # outro e-mail
#   scripts\set_admin_email.ps1 -Email outro@empresa.com -EnvFile C:\caminho\.env
# Depois aplique (o restart não relê o .env):
#   docker compose up -d        (local)
#   docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d   (produção)
param(
    [string]$Email = "hugoreiis12@gmail.com",
    [string]$EnvFile = (Join-Path $PSScriptRoot "..\.env")
)
$ErrorActionPreference = "Stop"

$Email = $Email.Trim().ToLowerInvariant()
if ($Email -notmatch '^[^@\s]+@[^@\s]+\.[^@\s]+$') { throw "E-mail inválido: $Email" }
if (-not (Test-Path -LiteralPath $EnvFile)) { throw "$EnvFile não existe. Crie com: Copy-Item .env.example .env" }

$path = (Resolve-Path -LiteralPath $EnvFile).Path
$text = [System.IO.File]::ReadAllText($path)
$line = "ADMIN_EMAIL=$Email"
$pattern = '(?m)^ADMIN_EMAIL=[^\r\n]*'

if ($text -match $pattern) {
    $text = [regex]::Replace($text, $pattern, { param($m) $line })
} else {
    $eol = if ($text.Contains("`r`n")) { "`r`n" } else { "`n" }
    if ($text.Length -gt 0 -and -not $text.EndsWith("`n")) { $text += $eol }
    $text += $line + $eol
}

[System.IO.File]::WriteAllText($path, $text, [System.Text.UTF8Encoding]::new($false))
Write-Output "Gravado em ${path}:"
Select-String -LiteralPath $path -Pattern '^ADMIN_EMAIL=' | ForEach-Object { $_.Line }
