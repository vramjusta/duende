"""Modelos en la nube con API compatible con OpenAI, para usar Duende sin gráfica (o con una pequeña).

Ahora mismo: NVIDIA (build.nvidia.com), que da una clave gratis con la que se pueden probar muchos modelos grandes
(Kimi, GLM, Mistral Large, Nemotron…). La clave NUNCA se guarda en los ajustes: se lee de una variable de entorno.

    duende --nvidia                      menú con flechas para elegir el modelo
    duende --nvidia --modelo NOMBRE      directo
    duende instalar --nvidia             que `duende` a secas use NVIDIA (no baja ningún modelo)
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass

import httpx


@dataclass(frozen=True)
class Proveedor:
    id: str
    nombre: str
    url: str
    variable: str         # variable de entorno con la clave
    web_clave: str        # dónde se saca la clave
    contexto: int = 131072


PROVEEDORES = {
    "nvidia": Proveedor("nvidia", "NVIDIA build", "https://integrate.api.nvidia.com/v1", "NVIDIA_API_KEY",
                        "https://build.nvidia.com"),
}

# lo que no es para chatear: imágenes, voz, búsqueda, seguridad, biología…
_NO_CHAT = re.compile(
    r"embed|rerank|reward|guard|safety|retriev|parse|clip|detector|ocr|vila|neva|kosmos|paligemma|deplot|fuyu|"
    r"bge|grounding|topic-control|jailbreak|pii|esm|molmim|diffdock|whisper|riva|canary|parakeet|tts|flux|sdxl|"
    r"stable-diffusion|cosmos|usdcode|usdsearch|gliner|nvclip|calibration|starcoder", re.I)


def clave(p: Proveedor) -> str:
    """La clave de la variable de entorno (o de las variables de usuario de Windows si la terminal es antigua)."""
    valor = os.environ.get(p.variable, "")
    if not valor and os.name == "nt":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
                valor = str(winreg.QueryValueEx(k, p.variable)[0])
        except OSError:
            valor = ""
    return valor.strip()


def explicar_clave(p: Proveedor) -> str:
    return (f"Falta la clave de {p.nombre}. Es gratis:\n"
            f"  1. Entra en {p.web_clave}, crea una cuenta y genera una API key.\n"
            f"  2. En PowerShell:  setx {p.variable} \"tu-clave\"\n"
            f"  3. Cierra la terminal, abre otra y vuelve a escribir el comando.")


def modelos(p: Proveedor, todos: bool = False) -> list[str]:
    r = httpx.get(p.url + "/models", headers={"Authorization": f"Bearer {clave(p)}"}, timeout=20)
    r.raise_for_status()
    ids = sorted(m["id"] for m in r.json().get("data", []))
    return ids if todos else [i for i in ids if not _NO_CHAT.search(i)]


def elegir(p: Proveedor, ultimo: str = "", todos: bool = False) -> str | None:
    """Menú con flechas. Devuelve el modelo elegido (None si cancelas)."""
    from prompt_toolkit.shortcuts import choice
    from prompt_toolkit.styles import Style
    lista = modelos(p, todos)
    if not lista:
        return None
    estilo = Style.from_dict({"selected-option": "#76b900 bold", "frame.border": "#76b900"})
    try:
        return choice([("#76b900", "◆ "), ("bold", f"¿Qué modelo de {p.nombre} uso?"),
                       ("#6e7681", f"   ({len(lista)} modelos · flechas y Enter)")],
                      options=[(m, m) for m in lista], default=ultimo if ultimo in lista else lista[0],
                      style=estilo, symbol="›")
    except (KeyboardInterrupt, EOFError):
        return None
