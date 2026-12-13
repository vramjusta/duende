"""La pestaña de la terminal dice qué hace Duende (trabajando / te necesita / listo / ha fallado), con el círculo de
progreso de Windows Terminal, y salen notificaciones de Windows cuando te necesita o acaba algo largo y no miras.
La terminal se prueba en otro proceso con una salida falsa que apunta títulos y secuencias, y DUENDE_HOME aislado."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))


GUION = r'''
import json, threading, time
from pathlib import Path
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from duende import avisos, config, tui

avisados = []
avisos.notificar = lambda titulo, texto="", enlace=None: avisados.append([titulo, texto]) or True

class Salida(DummyOutput):
    def __init__(self):
        super().__init__()
        self.titulos, self.crudo = [], []
    def set_title(self, t):
        if not self.titulos or self.titulos[-1] != t:
            self.titulos.append(t)
    def write_raw(self, d):
        self.crudo.append(d)

r = {}
salida = Salida()
with create_pipe_input() as entrada:
    t = tui.Terminal(config.Ajustes.cargar(), Path.cwd(), "prueba", None, _entrada=entrada, _salida=salida)
    hilo = threading.Thread(target=lambda: t.app.run(pre_run=lambda: t.app.create_background_task(t._bucle_pestana())),
                            daemon=True)
    hilo.start()
    time.sleep(0.8)
    t.trabajando, t.fase = True, "pensando"; time.sleep(0.6)
    t.fase, t.herr = "herramienta", {"nombre": "run_command", "args": {}, "resumen": "dir"}; time.sleep(0.6)
    t.pregunta = {"tipo": "confirmar"}; time.sleep(0.6)
    t.pregunta, t.trabajando, t.estado_fin = None, False, "listo"; time.sleep(0.6)
    r["listo"] = t._estado_pestana()
    entrada.send_text("h"); time.sleep(0.6)            # al escribir se quita el «listo»
    r["tras_escribir"] = t._estado_pestana()
    t.estado_fin = "error"; time.sleep(0.6)
    # notificaciones: solo si no mira la terminal y no las ha quitado
    t._mirando = lambda: True
    t._avisar_pc("Duende te necesita", "mirando: no sale")
    t._mirando = lambda: False
    threading.Thread(target=t._esperar, args=({"tipo": "confirmar", "texto": "borrar la carpeta tmp"},), daemon=True).start()
    time.sleep(0.4); t._responder(2); time.sleep(0.3)
    t.herramienta_inicio("run_command", {"command": "net stop x", "admin": True}, "net stop x")
    t.aj.avisos_pc = False
    t._avisar_pc("Duende ha terminado", "quitadas: no sale")
    time.sleep(0.5)
    t.app.exit()
    hilo.join(5)
r["titulos"] = salida.titulos
r["progreso"] = sorted({x for x in salida.crudo if x.startswith("\x1b]9;4;")})
r["avisados"] = avisados
print("RESULTADO " + json.dumps(r, ensure_ascii=False))
'''


def test_pestana_y_notificaciones_de_la_terminal(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    (home / "ajustes.json").write_text(json.dumps({"url": "http://127.0.0.1:9/v1", "arrancar_servidor": False}))
    trabajo = tmp_path / "mi-proyecto"
    trabajo.mkdir()
    guion = tmp_path / "guion.py"
    guion.write_text(GUION, encoding="utf-8")
    env = dict(os.environ, DUENDE_HOME=str(home), PYTHONPATH=str(RAIZ), PYTHONUTF8="1", DUENDE_SIN_AVISOS="1")
    p = subprocess.run([sys.executable, str(guion)], env=env, cwd=str(trabajo), capture_output=True, text=True,
                       encoding="utf-8", timeout=60)
    assert p.returncode == 0, p.stderr[-3000:]
    r = json.loads(next(x for x in p.stdout.splitlines() if x.startswith("RESULTADO "))[len("RESULTADO "):])
    t = r["titulos"]
    assert t[0] == "✦ Duende · mi-proyecto", t
    assert any(x.endswith("Duende · pensando · mi-proyecto") for x in t) and any("Duende · terminal ·" in x for x in t)
    assert len({x[0] for x in t if "pensando" in x}) >= 2, "el farol gira mientras piensa"
    assert "✋ Duende · te necesita · mi-proyecto" in t and "✓ Duende · listo · mi-proyecto" in t
    assert "⚠ Duende · ha fallado · mi-proyecto" in t
    assert r["listo"][1:] == [0, 0] and r["tras_escribir"][0] == "✦ Duende · mi-proyecto"
    assert {"\x1b]9;4;3;0\x07", "\x1b]9;4;4;100\x07", "\x1b]9;4;0;0\x07", "\x1b]9;4;2;100\x07"} <= set(r["progreso"])
    titulos_aviso = [a[0] for a in r["avisados"]]
    assert titulos_aviso == ["Duende te necesita", "Duende necesita permiso de administrador"], r["avisados"]
    assert r["avisados"][0][1] == "borrar la carpeta tmp"


