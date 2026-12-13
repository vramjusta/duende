"""Pruebas de: escribirle mientras trabaja en la terminal (lector de teclado) y run_command(admin=true).

La ruta de administrador se prueba SIN la ventana de Windows (UAC): se sustituye ShellExecuteExW por un lanzador
normal, así se comprueba todo lo demás (guion, salida, acentos, código de salida, rechazo y espera sin respuesta).
"""
import ctypes
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))


# ------------------------------------------------------------------ terminal: notas mientras trabaja
class UIFalsa:
    def __init__(self):
        self.borrador_nota = ""
        self.impreso = []
        self.c = self

    def print(self, x, *a, **k):
        self.impreso.append(str(x))


def escribir(esc, texto):
    for k in texto:
        esc.tecla(k)


def test_escucha_junta_lo_escrito_y_manda_notas():
    from duende.cli import Escucha
    from duende.tools import Contexto
    ctx = Contexto(cwd=Path("."), plataforma="windows")
    ui = UIFalsa()
    esc = Escucha(ctx, ui)
    esc.activo = True
    enviadas = []
    esc.al_nota = enviadas.append
    escribir(esc, "mejor en la carpta")
    esc.tecla("\x08"); esc.tecla("\x08"); escribir(esc, "eta B")
    assert ui.borrador_nota == "mejor en la carpeta B", "se ve lo que se va escribiendo"
    esc.tecla("\xe0", segunda=lambda: "H")   # flecha arriba: no escribe nada
    esc.tecla("\r")
    assert ui.borrador_nota == ""
    assert [n["texto"] for n in enviadas] == ["mejor en la carpeta B"]
    assert esc.sacar_notas(solo_mirar=True) and [n["texto"] for n in esc.sacar_notas()] == ["mejor en la carpeta B"]
    assert esc.sacar_notas() == []
    # los comandos no van al modelo: se guardan para cuando termine
    escribir(esc, "/salir"); esc.tecla("\r")
    assert esc.sacar_notas() == [] and esc.diferido == "/salir"
    # lo que queda a medias sale escrito en la siguiente pregunta
    escribir(esc, "y luego")
    assert esc.sobrante() == "/salir y luego" and esc.sobrante() == ""
    # Esc para (como antes); Ctrl+U borra la línea
    escribir(esc, "basura"); esc.tecla("\x15")
    assert esc.buffer == ""
    esc.tecla("\x1b")
    assert ctx.datos["cancelar"] is True


def test_agente_lee_las_notas_de_la_terminal():
    """El mismo mecanismo que en la app: la nota entra en la conversación en el siguiente paso."""
    from duende.agente import Agente
    from duende.cli import Escucha
    from duende.tools import Contexto
    from duende import config

    class ClienteFalso:
        def __init__(self):
            self.vistos = []

        def chat(self, mensajes, herramientas, **k):
            from duende.llm import Respuesta
            self.vistos.append([m.get("content") for m in mensajes if m["role"] == "user"])
            r = Respuesta()
            if len(self.vistos) == 1:   # primer paso: una herramienta (y mientras, el usuario escribe una nota)
                esc.tecla("B"); esc.tecla("\r")
                r.llamadas = [{"id": "c1", "name": "todo", "arguments": '{"items": [{"text": "x", "status": "pending"}]}'}]
            else:
                r.contenido = "vale"
            return r

    ctx = Contexto(cwd=Path("."), plataforma="windows")
    esc = Escucha(ctx, UIFalsa())
    esc.activo = True
    cli = ClienteFalso()
    aj = config.Ajustes()
    aj.contexto = 131072
    ag = Agente(cli, aj, ctx, sistema="prueba")
    ag.leer_notas = esc.sacar_notas
    assert ag.turno("haz algo") == "vale"
    assert any("[El usuario te escribe mientras trabajas" in str(c) and "- B" in str(c) for c in cli.vistos[1])


# ------------------------------------------------------------------ run_command(admin=true) sin la ventana de UAC
pytestmark_win = pytest.mark.skipif(os.name != "nt", reason="solo Windows")


@pytest.fixture
def sin_uac(monkeypatch):
    """Sustituye la petición de administrador por un lanzamiento normal del mismo guion."""
    from ctypes import wintypes
    k32 = ctypes.windll.kernel32
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    shell32 = ctypes.windll.shell32
    original = shell32.ShellExecuteExW
    modo = {"que": "aceptar", "lanzados": []}

    def falso(ref):
        info = ref._obj
        assert info.lpVerb == "runas" and info.lpFile == "powershell.exe" and info.nShow == 0
        if modo["que"] == "rechazar":
            k32.SetLastError(1223)
            return 0
        if modo["que"] == "colgar":
            time.sleep(3)
            return 0
        archivo = info.lpParameters.split('-File "', 1)[1].rstrip('"')
        p = subprocess.Popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", archivo],
                             creationflags=0x08000000)
        modo["lanzados"].append(p)
        info.hProcess = k32.OpenProcess(0x00100000 | 0x0001, False, p.pid)   # SYNCHRONIZE | PROCESS_TERMINATE
        return 1

    monkeypatch.setattr(shell32, "ShellExecuteExW", falso)
    yield modo
    for p in modo["lanzados"]:
        p.wait(timeout=30)
    shell32.ShellExecuteExW = original


@pytestmark_win
def test_admin_devuelve_salida_acentos_y_codigo(sin_uac, tmp_path):
    from duende.tools.terminal import Ejecutar
    from duende.tools import Contexto
    ctx = Contexto(cwd=tmp_path, plataforma="windows")
    r = Ejecutar().ejecutar({"command": "Write-Output 'hola ñandú'; Get-Location | Select-Object -ExpandProperty Path; "
                                        "cmd /c exit 3", "admin": True}, ctx)
    assert "hola ñandú" in r.texto, r.texto
    assert str(tmp_path) in r.texto, "se ejecuta en la carpeta de trabajo"
    # como un run_command normal: PowerShell -Command devuelve 1 si el último comando falla
    assert "código de salida 1" in r.texto and "como administrador" in r.texto and r.error
    r = Ejecutar().ejecutar({"command": "Write-Error 'algo falló'; exit 0", "admin": True}, ctx)
    assert "algo falló" in r.texto, r.texto   # el formato del error es el mismo que en un run_command normal
    r = Ejecutar().ejecutar({"command": "echo \"comillas 'raras' y $HOME\"", "admin": True}, ctx)
    assert "comillas 'raras' y C:" in r.texto, r.texto
    assert Ejecutar().resumen({"command": "net stop x", "admin": True}).startswith("(como administrador)")


@pytestmark_win
def test_admin_rechazado_y_sin_respuesta(sin_uac, tmp_path, monkeypatch):
    from duende.tools import terminal
    from duende.tools.terminal import Ejecutar
    from duende.tools import Contexto
    ctx = Contexto(cwd=tmp_path, plataforma="windows")
    sin_uac["que"] = "rechazar"
    r = Ejecutar().ejecutar({"command": "whoami", "admin": True}, ctx)
    assert r.error and "NO ha dado permiso de administrador" in r.texto
    sin_uac["que"] = "colgar"
    monkeypatch.setattr(terminal, "ESPERA_UAC", 1)
    t0 = time.time()
    r = Ejecutar().ejecutar({"command": "whoami", "admin": True}, ctx)
    assert r.error and "Nadie ha contestado" in r.texto and time.time() - t0 < 2.5


@pytestmark_win
def test_lanzamiento_real_de_windows_sin_pedir_admin(tmp_path):
    """La llamada real a ShellExecuteExW (estructura, espera y salida), con el verbo «open» para no sacar la UAC."""
    from duende.tools.terminal import ejecutar_como_admin
    estado, codigo, salida = ejecutar_como_admin("Write-Output 'desde Windows ñ'", "powershell", tmp_path, 60,
                                                 lambda: False, _verbo="open")
    assert estado == "ok" and codigo == 0 and salida == "desde Windows ñ", (estado, codigo, salida)
    estado, codigo, salida = ejecutar_como_admin("Start-Sleep 30", "powershell", tmp_path, 1, lambda: False, _verbo="open")
    assert estado == "limite"
