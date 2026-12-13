"""Pegar imágenes en la terminal (Alt+V, Ctrl+V, rutas pegadas o arrastradas). Nunca toca el portapapeles de verdad:
la terminal se prueba en otro proceso, con DUENDE_HOME aislado y ImageGrab.grabclipboard sustituido."""
import base64
import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))


def test_a_data_url_reduce_y_quita_transparencia():
    from duende.tui import LADO_MAX_IMAGEN, _a_data_url
    url = _a_data_url(Image.new("RGBA", (3200, 1800), (255, 0, 0, 0)))
    assert url.startswith("data:image/png;base64,")
    im = Image.open(io.BytesIO(base64.b64decode(url.split(",", 1)[1])))
    assert max(im.size) == LADO_MAX_IMAGEN and im.mode == "RGB"
    assert im.getpixel((5, 5)) == (255, 255, 255), "lo transparente queda blanco, no negro"
    # una foto con mucho detalle pasa a JPEG
    ruido = Image.frombytes("RGB", (1500, 1500), os.urandom(1500 * 1500 * 3))
    assert _a_data_url(ruido).startswith("data:image/jpeg;base64,")


def test_rutas_de_imagen(tmp_path):
    from duende.tui import _rutas_de_imagen
    carpeta = tmp_path / "Mis fotos"
    carpeta.mkdir()
    a, b = carpeta / "captura 1.png", tmp_path / "b.JPG"
    for f in (a, b):
        Image.new("RGB", (10, 10)).save(f, "PNG")
    assert _rutas_de_imagen(str(a)) == [str(a)], "ruta con espacios sin comillas (así la pega Windows Terminal)"
    assert _rutas_de_imagen(f'"{a}" {b}') == [str(a), str(b)], "varias arrastradas a la vez"
    assert _rutas_de_imagen(f"{a}\n{b}\n") == [str(a), str(b)]
    assert _rutas_de_imagen(f"mira {b}") == [], "con más texto: se pega como texto"
    assert _rutas_de_imagen(str(tmp_path / "no-existe.png")) == []
    assert _rutas_de_imagen(str(tmp_path)) == []
    assert _rutas_de_imagen("hola qué tal") == []


GUION = r'''
import json, sys, time, threading
from pathlib import Path
from PIL import Image, ImageGrab
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput

portapapeles = {"v": Image.new("RGB", (800, 600), (30, 60, 90))}
ImageGrab.grabclipboard = lambda: portapapeles["v"]

from duende import config, tui
aj = config.Ajustes.cargar()
enviados = []
tui.Terminal._lanzar = lambda self, fn, *a: enviados.append({"texto": a[0], "imagenes": a[1]})
archivo = sys.argv[1]
salida = {}
with create_pipe_input() as entrada:
    t = tui.Terminal(aj, Path.cwd(), "prueba", None, _entrada=entrada, _salida=DummyOutput())
    hilo = threading.Thread(target=t.app.run, daemon=True)
    hilo.start()
    def manda(s, espera=0.4):
        entrada.send_text(s)
        time.sleep(espera)
    time.sleep(1.0)
    manda("Mira ")
    manda("\x1bv")                                    # Alt+V: captura del portapapeles
    salida["tras_alt_v"] = t.entrada.text
    manda(" y esto ")
    manda("\x16")                                     # Ctrl+V (si la terminal lo deja pasar)
    salida["tras_ctrl_v"] = t.entrada.text
    manda("\x1b[200~" + archivo + "\x1b[201~")        # Windows Terminal pega la ruta de un archivo copiado
    salida["tras_ruta"] = t.entrada.text
    manda("\r")
    salida["enviados"] = [{"texto": e["texto"], "n": len(e["imagenes"] or []),
                           "png": all(i.startswith("data:image/png;base64,") for i in e["imagenes"] or [])} for e in enviados]
    manda("\x1b[200~texto normal pegado\x1b[201~")     # texto de siempre: se pega tal cual
    salida["texto"] = t.entrada.text
    manda("\x03", 0.3)                               # Ctrl+C con texto: lo borra (una sola vez: dos, sale)
    portapapeles["v"] = None
    manda("\x1bv")                                    # sin imagen: avisa y no mete nada
    salida["sin_imagen"] = {"texto": t.entrada.text, "aviso": (t.aviso_pie or ("",))[0]}
    manda("hola [Imagen #9] ")                       # una marca escrita a mano no manda nada
    manda("\r")
    salida["marca_falsa"] = {"n": len(enviados[-1]["imagenes"] or []) if len(enviados) > 1 else None}
    t.app.exit()
    hilo.join(5)
print(json.dumps(salida, ensure_ascii=False))
'''


@pytest.fixture
def home(tmp_path):
    h = tmp_path / "home"
    h.mkdir()
    (h / "ajustes.json").write_text(json.dumps({"url": "http://127.0.0.1:9/v1", "arrancar_servidor": False}))
    return h


def test_terminal_pega_imagenes(home, tmp_path):
    foto = tmp_path / "Mis capturas" / "pantalla 3.png"
    foto.parent.mkdir()
    Image.new("RGB", (640, 480), (200, 10, 10)).save(foto)
    guion = tmp_path / "guion.py"
    guion.write_text(GUION, encoding="utf-8")
    env = dict(os.environ, DUENDE_HOME=str(home), PYTHONPATH=str(RAIZ), PYTHONUTF8="1", DUENDE_SIN_AVISOS="1")
    r = subprocess.run([sys.executable, str(guion), str(foto)], env=env, cwd=str(tmp_path), capture_output=True,
                       text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr[-3000:]
    s = json.loads(r.stdout.strip().splitlines()[-1])
    assert s["tras_alt_v"] == "Mira [Imagen #1] "
    assert s["tras_ctrl_v"] == "Mira [Imagen #1]  y esto [Imagen #2] "
    assert s["tras_ruta"].endswith("[Imagen #2] [Imagen #3] ")
    assert s["enviados"] == [{"texto": "Mira [Imagen #1]  y esto [Imagen #2] [Imagen #3]", "n": 3, "png": True}]
    assert s["texto"] == "texto normal pegado"
    assert s["sin_imagen"]["texto"] == "" and "Alt+V" not in s["sin_imagen"]["aviso"] and s["sin_imagen"]["aviso"]
    assert s["marca_falsa"]["n"] == 0
