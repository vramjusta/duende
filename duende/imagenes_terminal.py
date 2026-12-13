"""Imágenes en la terminal: guardarlas, un enlace que se abre con Ctrl+clic y una miniatura en la propia terminal.

- Las capturas y fotos que ve el duende llegan como data URL; aquí se guardan en ~/.duende/imagenes/.
- El enlace es un hipervínculo OSC 8 (file:///…): Windows Terminal lo subraya y con Ctrl+clic lo abre con el
  programa de imágenes de Windows (o el navegador, si es el que tiene asociado).
- La miniatura va en Sixel, que Windows Terminal dibuja desde la 1.22. Se hace con Pillow (paleta de 64 colores).
"""
from __future__ import annotations

import base64
import datetime as dt
import io
import re
import urllib.parse
from pathlib import Path

from . import config

CARPETA = config.HOME / "imagenes"
EXT = {"image/png": "png", "image/jpeg": "jpg", "image/jpg": "jpg", "image/webp": "webp", "image/gif": "gif",
       "image/bmp": "bmp"}


def guardar(data_url: str, nombre: str = "imagen") -> Path | None:
    """Guarda una imagen data:image/…;base64 y devuelve su ruta (None si no es una imagen)."""
    m = re.match(r"data:(image/[\w.+-]+);base64,(.+)", data_url or "", re.S)
    if not m:
        return None
    CARPETA.mkdir(parents=True, exist_ok=True)
    limpio = re.sub(r"[^\w-]+", "-", nombre.lower()).strip("-")[:30] or "imagen"
    ruta = CARPETA / f"{dt.datetime.now():%Y%m%d-%H%M%S-%f}"[:-3] + f"-{limpio}.{EXT.get(m.group(1), 'png')}"
    ruta.write_bytes(base64.b64decode(m.group(2)))
    return ruta


def enlace(ruta: Path | str, texto: str | None = None) -> str:
    """Hipervínculo OSC 8 a un archivo local (Ctrl+clic en Windows Terminal lo abre)."""
    ruta = Path(ruta)
    url = "file:///" + urllib.parse.quote(str(ruta).replace("\\", "/"), safe="/:")
    return f"\x1b]8;;{url}\x1b\\{texto or ruta}\x1b]8;;\x1b\\"


def sixel(datos: bytes | Path, ancho_max: int = 360, alto_max: int = 220, colores: int = 64) -> str:
    """La imagen en Sixel, reducida (cabe en ancho_max x alto_max píxeles). Cadena vacía si algo falla."""
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(datos) if isinstance(datos, (bytes, bytearray)) else datos)
        im = im.convert("RGB")
        im.thumbnail((ancho_max, alto_max))
        q = im.quantize(colors=colores, method=Image.Quantize.MEDIANCUT)
        pal = q.getpalette()[: 3 * colores]
        ancho, alto = q.size
        px = q.load()
        partes = [f'\x1bP0;1;0q"1;1;{ancho};{alto}']
        usados = sorted({px[x, y] for y in range(alto) for x in range(ancho)})
        for c in usados:
            r, g, b = pal[3 * c: 3 * c + 3] if 3 * c + 2 < len(pal) else (0, 0, 0)
            partes.append(f"#{c};2;{r * 100 // 255};{g * 100 // 255};{b * 100 // 255}")
        for banda in range(0, alto, 6):
            filas = range(banda, min(banda + 6, alto))
            # por cada color, los 6 bits de cada columna de la banda
            columnas = {}
            for x in range(ancho):
                for k, y in enumerate(filas):
                    c = px[x, y]
                    columnas.setdefault(c, [0] * ancho)[x] |= 1 << k
            primero = True
            for c, bits in columnas.items():
                if not primero:
                    partes.append("$")   # vuelve al principio de la banda para pintar otro color
                primero = False
                partes.append(f"#{c}")
                # con repeticiones comprimidas (!N)
                x = 0
                while x < ancho:
                    v, n = bits[x], 1
                    while x + n < ancho and bits[x + n] == v:
                        n += 1
                    ch = chr(63 + v)
                    partes.append(f"!{n}{ch}" if n > 3 else ch * n)
                    x += n
            partes.append("-")   # siguiente banda
        partes.append("\x1b\\")
        return "".join(partes)
    except Exception:
        return ""


def filas_de(datos: bytes | Path, alto_celda: int = 20, ancho_max: int = 360, alto_max: int = 220) -> int:
    """Cuántas filas de texto ocupa la miniatura (para dejar sitio)."""
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(datos) if isinstance(datos, (bytes, bytearray)) else datos)
        im.thumbnail((ancho_max, alto_max))
        return -(-im.size[1] // alto_celda)
    except Exception:
        return 0
