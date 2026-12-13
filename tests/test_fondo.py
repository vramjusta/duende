"""Procesos en segundo plano con aviso automático: el vigilante, run_command(background/watch/notify), process
(wait/kill), y que la terminal despierte a Duende cuando algo acaba."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))



def ctx_prueba(tmp_path):
    from duende.tools import Contexto
    return Contexto(cwd=tmp_path, plataforma="windows")


def esperar_avisos(v, n, segundos=20):
    fin = time.time() + segundos
    while time.time() < fin:
        a = v.sacar(solo_mirar=True)
        if len(a) >= n:
            return a
        time.sleep(0.2)
    return v.sacar(solo_mirar=True)


def test_avisa_al_salir_el_texto_y_al_terminar(tmp_path):
    from duende import fondo
    from duende.tools.terminal import Ejecutar
    ctx = ctx_prueba(tmp_path)
    despertado = []
    fondo.vigilante(ctx).al_aviso = lambda: despertado.append(time.time())
    r = Ejecutar().ejecutar({"command": "Write-Output 'arrancando'; Start-Sleep -Milliseconds 2500; "
                                        "Write-Output 'Servidor listo en el puerto 3000'; Start-Sleep -Milliseconds 1500; "
                                        "Write-Output 'adios'; exit 3",
                             "background": True, "watch": "listo en"}, ctx)
    assert "aviso automático" in r.texto and "en cuanto salga «listo en»" in r.texto
    avisos = esperar_avisos(fondo.vigilante(ctx), 2)
    assert [a["tipo"] for a in avisos] == ["coincide", "terminado"], avisos
    assert avisos[0]["linea"] == "Servidor listo en el puerto 3000" and avisos[0]["sigue"]
    assert avisos[1]["codigo"] == 3 and avisos[1]["cola"].endswith("adios")
    assert despertado, "llama a la pantalla para que despierte a Duende"
    texto = fondo.texto_para_modelo(avisos)
    assert "No lo ha escrito el usuario" in texto and "código 3 (error)" in texto and "«listo en»" in texto
    assert fondo.es_malo(avisos[1]) and "terminó con error (código 3)" in fondo.resumen(avisos[1])


def test_wait_espera_y_no_repite_el_aviso(tmp_path):
    from duende import fondo
    from duende.tools.terminal import Ejecutar, Procesos
    ctx = ctx_prueba(tmp_path)
    Ejecutar().ejecutar({"command": "Start-Sleep -Milliseconds 2500; Write-Output 'hecho'", "background": True}, ctx)
    r = Procesos().ejecutar({"action": "wait", "id": "p1", "timeout": 30}, ctx)
    assert "terminado con código 0" in r.texto and "hecho" in r.texto
    time.sleep(2.5)
    assert fondo.vigilante(ctx).sacar() == [], "ya lo vio con wait: no se le vuelve a avisar"


def test_wait_hasta_el_texto_y_kill_sin_aviso(tmp_path):
    from duende import fondo
    from duende.tools.terminal import Ejecutar, Procesos
    ctx = ctx_prueba(tmp_path)
    Ejecutar().ejecutar({"command": "Start-Sleep -Milliseconds 2000; Write-Output 'Server READY'; Start-Sleep -Seconds 60",
                         "background": True, "watch": "ready"}, ctx)
    r = Procesos().ejecutar({"action": "wait", "id": "p1", "timeout": 30}, ctx)
    assert "Ha salido «ready»: Server READY" in r.texto and "en marcha" in r.texto
    assert "detenido" in Procesos().ejecutar({"action": "kill", "id": "p1"}, ctx).texto
    time.sleep(2.5)
    assert fondo.vigilante(ctx).sacar() == [], "lo paró él y el texto ya lo vio: nada que avisar"


def test_sin_aviso_con_notify_false_y_si_ya_termino(tmp_path):
    from duende import fondo
    from duende.tools.terminal import Ejecutar
    ctx = ctx_prueba(tmp_path)
    r = Ejecutar().ejecutar({"command": "Start-Sleep -Milliseconds 1800", "background": True, "notify": False}, ctx)
    assert "sin aviso" in r.texto
    r2 = Ejecutar().ejecutar({"command": "Write-Output rapido", "background": True}, ctx)
    assert "ya terminó con código 0" in r2.texto
    time.sleep(3.5)
    assert fondo.vigilante(ctx).sacar() == [], "uno sin aviso y otro que ya vio terminar"


def test_formato_y_windows():
    from duende import fondo
    assert (fondo.duracion(5), fondo.duracion(133), fondo.duracion(3720)) == ("5 s", "2 min 13 s", "1 h 2 min")
    assert fondo.patron("ready|listo").search("Server READY") and fondo.patron("[roto").search("esto [roto ya")
    largo = {"tipo": "terminado", "id": "p1", "cmd": "npm   run build", "codigo": 0, "segundos": 45, "cola": "ok"}
    assert fondo.para_windows([largo]) == ("Duende: ha terminado", "p1 terminó bien · 45 s · npm run build")
    assert fondo.para_windows([largo]) is None, "una vez avisado no se repite"
    corto = {"tipo": "terminado", "id": "p2", "cmd": "dir", "codigo": 0, "segundos": 4, "cola": ""}
    assert fondo.para_windows([corto]) is None, "lo corto no saca notificación de Windows"




GUION_TERMINAL = r'''
import json, sys, threading, time
from pathlib import Path
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from duende import config, tui
from duende.tools.terminal import Ejecutar
lanzados = []
tui.Terminal._lanzar = lambda self, fn, *a: lanzados.append({"texto": a[0], "fondo": a[4] if len(a) > 4 else None})
with create_pipe_input() as entrada:
    t = tui.Terminal(config.Ajustes.cargar(), Path.cwd(), "prueba", None, _entrada=entrada, _salida=DummyOutput())
    hilo = threading.Thread(target=t.app.run, daemon=True)
    hilo.start()
    time.sleep(1.0)
    Ejecutar().ejecutar({"command": "Start-Sleep -Milliseconds 2000; Write-Output 'todo listo'", "background": True}, t.ctx)
    fin = time.time() + 20
    while not lanzados and time.time() < fin:
        time.sleep(0.2)
    t.app.exit()
    hilo.join(5)
print("RESULTADO " + json.dumps(lanzados, ensure_ascii=False))
'''


def test_terminal_despierta_a_duende_cuando_acaba(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    (home / "ajustes.json").write_text(json.dumps({"url": "http://127.0.0.1:9/v1", "arrancar_servidor": False,
                                                   "avisos_fondo": False}))
    guion = tmp_path / "guion.py"
    guion.write_text(GUION_TERMINAL, encoding="utf-8")
    env = dict(os.environ, DUENDE_HOME=str(home), PYTHONPATH=str(RAIZ), PYTHONUTF8="1", DUENDE_SIN_AVISOS="1")
    r = subprocess.run([sys.executable, str(guion)], env=env, cwd=str(tmp_path), capture_output=True, text=True,
                       encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr[-3000:]
    linea = next(x for x in r.stdout.splitlines() if x.startswith("RESULTADO "))
    lanzados = json.loads(linea[len("RESULTADO "):])
    assert len(lanzados) == 1 and lanzados[0]["texto"].startswith("[Aviso automático"), lanzados
    assert "todo listo" in lanzados[0]["texto"] and "p1 terminó bien" in lanzados[0]["fondo"][0]
    assert "En segundo plano: p1 terminó bien" in r.stdout, "lo pinta en la terminal"
