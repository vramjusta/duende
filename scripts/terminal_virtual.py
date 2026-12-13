"""Terminal invisible para probar la pantalla de Duende sin tocar el escritorio.

Lanza un comando en una pseudo-consola (ConPTY), le manda teclas y guarda capturas PNG del texto.
Uso: python scripts/terminal_virtual.py guion.json
guion: {"cmd": "...", "cols": 110, "rows": 36, "pasos": [["esperar", 5], ["escribir", "hola\r"], ["captura", "a.png"],
        ["esperar_texto", "✦ ", 120]]}
"""
import json
import sys
import threading
import time

import pyte
from PIL import Image, ImageDraw, ImageFont
from winpty import PtyProcess

FUENTES = {
    "normal": ImageFont.truetype(r"C:\Windows\Fonts\CascadiaMono.ttf", 15),
    "simbolos": ImageFont.truetype(r"C:\Windows\Fonts\seguisym.ttf", 14),
}
COLORES = {"black": "#1e1e1e", "red": "#e06c75", "green": "#98c379", "brown": "#e5c07b", "yellow": "#e5c07b",
           "blue": "#61afef", "magenta": "#c678dd", "cyan": "#56b6c2", "white": "#dcdfe4", "default": "#dcdfe4"}
FONDO = "#16181a"


def color(c, defecto):
    if c == "default":
        return defecto
    if isinstance(c, str) and len(c) == 6 and all(x in "0123456789abcdefABCDEF" for x in c):
        return "#" + c
    return COLORES.get(c, defecto)


def renderizar(pantalla: pyte.Screen, salida: str):
    cw, ch = 9, 19
    img = Image.new("RGB", (pantalla.columns * cw + 20, pantalla.lines * ch + 20), FONDO)
    d = ImageDraw.Draw(img)
    for y in range(pantalla.lines):
        fila = pantalla.buffer[y]
        for x in range(pantalla.columns):
            c = fila[x]
            if not c.data or c.data == " ":
                if c.bg != "default":
                    d.rectangle([10 + x * cw, 10 + y * ch, 10 + (x + 1) * cw, 10 + (y + 1) * ch], fill=color(c.bg, FONDO))
                continue
            fg = color(c.fg, "#dcdfe4")
            if c.bg != "default":
                d.rectangle([10 + x * cw, 10 + y * ch, 10 + (x + 1) * cw, 10 + (y + 1) * ch], fill=color(c.bg, FONDO))
            f = FUENTES["normal"]
            if f.getmask(c.data).getbbox() is None or ord(c.data[0]) > 0x2500 and ord(c.data[0]) not in range(0x2500, 0x25A0):
                f = FUENTES["simbolos"]
            d.text((10 + x * cw, 10 + y * ch), c.data, font=f, fill=fg)
    cx, cy = pantalla.cursor.x, pantalla.cursor.y
    d.rectangle([10 + cx * cw, 10 + cy * ch + ch - 3, 10 + (cx + 1) * cw, 10 + cy * ch + ch - 1], fill="#ffb347")
    img.save(salida)


def texto_pantalla(p: pyte.Screen) -> str:
    return "\n".join(p.display)


def main():
    guion = json.load(open(sys.argv[1], encoding="utf-8"))
    cols, rows = guion.get("cols", 110), guion.get("rows", 36)
    pantalla = pyte.Screen(cols, rows)
    flujo = pyte.Stream(pantalla)
    proc = PtyProcess.spawn(guion["cmd"], dimensions=(rows, cols))
    candado = threading.Lock()

    def leer():
        while True:
            try:
                datos = proc.read(4096)
            except EOFError:
                break
            except Exception:
                break
            with candado:
                flujo.feed(datos)

    threading.Thread(target=leer, daemon=True).start()
    for paso in guion["pasos"]:
        tipo = paso[0]
        if tipo == "esperar":
            time.sleep(paso[1])
        elif tipo == "escribir":
            proc.write(paso[1])
        elif tipo == "captura":
            with candado:
                renderizar(pantalla, paso[1])
                print(f"--- {paso[1]} ---\n" + texto_pantalla(pantalla), flush=True)
        elif tipo == "esperar_texto":
            limite = time.time() + (paso[2] if len(paso) > 2 else 60)
            while time.time() < limite:
                with candado:
                    if paso[1] in texto_pantalla(pantalla):
                        break
                time.sleep(0.3)
            else:
                print(f"(no apareció «{paso[1]}»)", flush=True)
    try:
        proc.terminate(force=True)
    except Exception:
        pass


if __name__ == "__main__":
    main()
