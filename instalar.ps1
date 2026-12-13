# Instalador de Duende para Windows.
#
#   powershell -ExecutionPolicy Bypass -c "irm https://raw.githubusercontent.com/vramjusta/duende/main/instalar.ps1 | iex"
#
# Qué hace (y nada más):
#   1. Instala uv si no lo tienes (el gestor de Python de Astral: https://docs.astral.sh/uv/).
#   2. Instala Duende como comando (`duende`) con su propio Python, sin tocar el que ya tengas.
#   3. Ejecuta `duende instalar`: mira tu equipo y baja el llama.cpp y el modelo que le van (te pregunta antes).
$ErrorActionPreference = "Stop"
$repo = "https://github.com/vramjusta/duende/archive/refs/heads/main.zip"

function Paso($texto) { Write-Host "`n* $texto" -ForegroundColor Yellow }

Paso "Comprobando uv (el instalador de Python)"
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Host "  No está: lo instalo desde astral.sh"
    powershell -ExecutionPolicy Bypass -c "irm https://astral.sh/uv/install.ps1 | iex"
    $env:Path = "$env:USERPROFILE\.local\bin;$env:Path"
}
uv --version

Paso "Instalando Duende"
uv tool install --force --python 3.12 $repo
uv tool update-shell | Out-Null
$env:Path = "$env:USERPROFILE\.local\bin;$env:Path"

Paso "Mirando tu equipo y bajando el modelo"
duende instalar

Write-Host "`nSi 'duende' no se encuentra, cierra esta terminal y abre otra." -ForegroundColor DarkGray
