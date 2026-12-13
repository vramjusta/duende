"""Que se vea en la terminal lo que corre en segundo plano (fila encima de la caja y /fondo), y que Ctrl+Enter
haga una línea nueva en vez de mandar Esc (que paraba a Duende si estaba trabajando)."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))


def test_en_marcha_lista_el_proceso_con_su_ultima_linea(tmp_path):
    from duende import fondo
    from duende.tools import Contexto
    from duende.tools.terminal import Ejecutar, matar_arbol
    ctx = Contexto(cwd=tmp_path, plataforma="windows")
    fondo.vigilante(ctx).al_aviso = lambda: None
    Ejecutar().ejecutar({"command": "Write-Output 'compilando 1 de 3'; Write-Output 'compilando 2 de 3'; "
                                    "Start-Sleep -Seconds 30", "background": True}, ctx)
    fin = time.time() + 15
    lista = []
    while time.time() < fin:
        lista = fondo.en_marcha(ctx)
        if lista and lista[0]["ultima"]:
            break
        time.sleep(0.3)
    assert len(lista) == 1 and lista[0]["id"] == "p1", lista
    assert lista[0]["ultima"] == "compilando 2 de 3"
    assert lista[0]["segundos"] >= 0 and "Start-Sleep" in lista[0]["cmd"]
    matar_arbol(ctx.datos["procesos"]["p1"]["proc"].pid)
    fin = time.time() + 10
    while fondo.en_marcha(ctx) and time.time() < fin:
        time.sleep(0.2)
    assert fondo.en_marcha(ctx) == [], "al acabar desaparece de la lista"


def test_ultima_linea_quita_colores_y_lineas_vacias():
    from duende.fondo import _ultima_linea
    assert _ultima_linea(b"uno\r\n\x1b[32mVITE listo\x1b[0m en  http://localhost:5173\r\n\r\n") == \
        "VITE listo en http://localhost:5173"
    assert _ultima_linea(b"") == ""


@pytest.mark.skipif(os.name != "nt", reason="solo la consola de Windows")
def test_ctrl_enter_y_shift_enter_son_nueva_linea_y_alt_enter_no_cambia():
    from prompt_toolkit.input import win32
    from prompt_toolkit.keys import Keys
    from duende import tui
    tui._activar_shift_enter()
    L = win32.ConsoleInputReader
    lector = object.__new__(L)

    def tecla(estado, char="\r"):
        ev = win32.KEY_EVENT_RECORD()
        ev.KeyDown = True
        ev.VirtualKeyCode = 0x0D
        ev.ControlKeyState = estado
        ev.uChar.UnicodeChar = char
        return [k.key for k in L._event_to_key_presses(lector, ev)]

    assert tecla(L.LEFT_CTRL_PRESSED, "\n") == [Keys.ControlJ], "Ctrl+Enter: solo línea nueva, sin Esc"
    assert tecla(L.RIGHT_CTRL_PRESSED, "\n") == [Keys.ControlJ]
    assert tecla(L.SHIFT_PRESSED) == [Keys.ControlJ]
    assert tecla(0) == [Keys.ControlM], "Enter solo sigue enviando"
    assert Keys.Escape in tecla(L.LEFT_ALT_PRESSED), "Alt+Enter sigue como antes (Esc + Enter)"


GUION = r'''
import json, threading, time
from pathlib import Path
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from duende import config, tui
from duende.tools.terminal import Ejecutar
tui.Terminal._lanzar = lambda self, fn, *a: None
res = {}
with create_pipe_input() as entrada:
    t = tui.Terminal(config.Ajustes.cargar(), Path.cwd(), "prueba", None, _entrada=entrada, _salida=DummyOutput())
    hilo = threading.Thread(target=t.app.run, daemon=True)
    hilo.start()
    time.sleep(1.0)
    res["antes"] = t._en_marcha()
    Ejecutar().ejecutar({"command": "Write-Output 'servidor listo en el puerto 8123'; Start-Sleep -Seconds 30",
                         "background": True}, t.ctx)
    fin = time.time() + 15
    while time.time() < fin:
        fila = "".join(x[1] for x in t._fila_fondo())
        if "servidor listo" in fila:
            break
        time.sleep(0.3)
    res["fila"] = fila
    t._comando("/fondo")
    t._comando("/fondo parar p1")
    t._fondo_cache = (0.0, [])
    fin = time.time() + 10
    while t._en_marcha() and time.time() < fin:
        time.sleep(0.3)
        t._fondo_cache = (0.0, [])
    res["despues"] = t._en_marcha()
    t._comando("/fondo parar p9")
    time.sleep(0.5)
    t.app.exit()
    hilo.join(5)
print("RESULTADO " + json.dumps(res, ensure_ascii=False))
'''


def test_terminal_ensena_lo_de_fondo_y_lo_para(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    (home / "ajustes.json").write_text(json.dumps({"url": "http://127.0.0.1:9/v1", "arrancar_servidor": False,
                                                   "avisos_fondo": False}))
    guion = tmp_path / "guion.py"
    guion.write_text(GUION, encoding="utf-8")
    env = dict(os.environ, DUENDE_HOME=str(home), PYTHONPATH=str(RAIZ), PYTHONUTF8="1", DUENDE_SIN_AVISOS="1")
    r = subprocess.run([sys.executable, str(guion)], env=env, cwd=str(tmp_path), capture_output=True, text=True,
                       encoding="utf-8", timeout=90)
    assert r.returncode == 0, r.stderr[-3000:]
    res = json.loads(next(x for x in r.stdout.splitlines() if x.startswith("RESULTADO "))[len("RESULTADO "):])
    assert res["antes"] == []
    assert "En segundo plano (1)" in res["fila"] and "p1" in res["fila"] and "servidor listo" in res["fila"], res["fila"]
    assert res["despues"] == [], "/fondo parar p1 lo para"
    assert "Segundo plano: 1 en marcha" in r.stdout and "p1 parado" in r.stdout
    assert "no hay nada con el id «p9»" in r.stdout
