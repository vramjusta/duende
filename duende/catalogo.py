"""Los modelos que Duende sabe instalar y llevar. Todos oficiales (Qwen, de Alibaba), en GGUF de Hugging Face.

Cada uno dice qué archivos bajar, cuánto ocupan y qué equipo pide. `equipo.recomendar()` elige el que cabe en tu PC.
Si quieres otro modelo, cualquier GGUF vale: `duende --gguf RUTA` o "gguf" en ~/.duende/ajustes.json.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Modelo:
    id: str                  # nombre corto: el de /modelo y `duende instalar --modelo`
    nombre: str              # para enseñar
    descripcion: str
    repo: str                # repositorio de Hugging Face
    archivos: tuple[str, ...]  # rutas dentro del repo; el primero es el que se pasa a llama-server
    mmproj: str = ""         # proyector de visión (para que vea imágenes y capturas de pantalla)
    gb: float = 0.0          # lo que ocupa la descarga entera (modelo + visión)
    minimo_gb: float = 0.0   # RAM + memoria de la gráfica que hace falta como mínimo
    minimo_ram_gb: float = 0.0
    contexto: int = 65536    # tokens de contexto por defecto
    plantilla: str = ""      # plantilla de chat corregida (duende/plantillas/), vacío = la del GGUF
    muestreo: dict = field(default_factory=dict)


# Qwen recomienda para el modo «pensando»: temp 0.6, top_p 0.95, top_k 20 (y presence_penalty contra los bucles).
_QWEN35 = dict(temperatura=0.6, top_p=0.95, top_k=20, presence_penalty=1.5)
# Qwen4 pide 1.0, pero a 1.0 se cuelan palabras en otros idiomas en respuestas en español: 0.8 las evita.
_QWEN4 = dict(temperatura=0.8, top_p=0.95, top_k=20, presence_penalty=0.0)

MODELOS: list[Modelo] = [
    Modelo(
        "qwen4-35b", "Qwen4 35B-A3B",
        "El bueno: 35B de «mezcla de expertos» (solo 3B trabajan por palabra). Rápido aunque no quepa en la gráfica.",
        "unsloth/Qwen4-35B-A3B-GGUF",
        ("UD-IQ4_XS/Qwen4-35B-A3B-UD-IQ4_XS-00001-of-00002.gguf",
         "UD-IQ4_XS/Qwen4-35B-A3B-UD-IQ4_XS-00002-of-00002.gguf"),
        mmproj="mmproj-F16.gguf", gb=33.0, minimo_gb=36, minimo_ram_gb=16, contexto=131072,
        plantilla="qwen4.jinja", muestreo=_QWEN4),
    Modelo(
        "qwen3.5-9b", "Qwen3.5 9B",
        "El mediano: cabe entero en gráficas de 8 GB. Bien para tareas normales.",
        "unsloth/Qwen3.5-9B-GGUF", ("Qwen3.5-9B-IQ4_XS.gguf",),
        mmproj="mmproj-F16.gguf", gb=6.1, minimo_gb=12, minimo_ram_gb=8, contexto=65536, muestreo=_QWEN35),
    Modelo(
        "qwen3.5-4b", "Qwen3.5 4B",
        "El pequeño: para equipos justos o sin gráfica. Hace cosas sencillas.",
        "unsloth/Qwen3.5-4B-GGUF", ("Qwen3.5-4B-UD-Q4_K_XL.gguf",),
        mmproj="mmproj-F16.gguf", gb=3.6, minimo_gb=6, minimo_ram_gb=6, contexto=32768, muestreo=_QWEN35),
]

POR_ID = {m.id: m for m in MODELOS}


def buscar(texto: str) -> Modelo | None:
    """«qwen4», «35b», «9b»… → el modelo del catálogo (o None)."""
    t = (texto or "").lower().replace(" ", "")
    if t in POR_ID:
        return POR_ID[t]
    return next((m for m in MODELOS if t and t in m.id.replace("-", "").replace(".", "") or t and t in m.id), None)
