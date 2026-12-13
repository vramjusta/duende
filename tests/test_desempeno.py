"""Pruebas de las mejoras de desempeño con herramientas: anti-atasco, respuestas en blanco, aprender solo,
presence_penalty, carpeta de admin con permisos heredados, edit_file tolerante y windows(open, admin)."""
import json
import os
import subprocess
import time
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

from duende import config  # noqa: E402
from duende.agente import Agente, casi_igual, firma_normal  # noqa: E402
from duende.llm import Cliente, Respuesta  # noqa: E402
from duende.tools import Contexto  # noqa: E402


class Guion:
    """Modelo falso: devuelve una respuesta preparada por paso y guarda lo que ve."""
    def __init__(self, pasos):
        self.pasos = list(pasos)
        self.vistos = []
        self.kwargs = []

    def chat(self, mensajes, herramientas, **k):
        self.vistos.append([dict(m) for m in mensajes])
        self.kwargs.append(k)
        r = Respuesta()
        paso = self.pasos.pop(0) if self.pasos else "fin"
        if isinstance(paso, str):
            r.contenido = paso
        else:
            r.llamadas = [{"id": f"c{len(self.vistos)}_{i}", "name": n, "arguments": json.dumps(a)}
                          for i, (n, a) in enumerate(paso)]
        return r


def agente(pasos, cwd):
    aj = config.Ajustes()   # sin modelo: el muestreo sale de los ajustes
    ctx = Contexto(cwd=Path(cwd), plataforma="windows", modo="libre")
    g = Guion(pasos)
    return Agente(g, aj, ctx, sistema="prueba"), g


def textos_tool(ag):
    return [m["content"] for m in ag.mensajes if m["role"] == "tool"]


# ------------------------------------------------------------------ detección de casi iguales
def test_casi_igual_pilla_variaciones_y_no_confunde_herramientas():
    a = firma_normal("run_command", {"command": "Get-Process *steam*"})
    b = firma_normal("run_command", {"command": "Get-Process -Name *steam*"})
    c = firma_normal("run_command", {"command": "powercfg /list"})
    d = firma_normal("read_file", {"command": "Get-Process *steam*"})
    assert casi_igual(b, [a])
    assert not casi_igual(c, [a])
    assert not casi_igual(d, [a]), "solo compara llamadas de la misma herramienta"


def test_atasco_avisa_a_los_3_pasos_y_para_a_los_9(tmp_path):
    pasos = [[("read_file", {"path": f"no_existe_{i}.txt"})] for i in range(12)]
    ag, g = agente(pasos, tmp_path)
    ag.turno("lee el archivo")
    t = textos_tool(ag)
    assert "pasos sin avanzar" in t[2], "a los 3 fallos/repeticiones le pide replanificar"
    assert "busca" in t[2].lower() or "web_search" in t[2]
    assert "contesta YA" in t[5]
    assert len(t) == 9, "a los 9 pasos sin avanzar se para"


def test_avanzar_reinicia_el_contador(tmp_path):
    (tmp_path / "a.txt").write_text("hola", encoding="utf-8")
    (tmp_path / "b.txt").write_text("adiós mundo", encoding="utf-8")
    pasos = [[("read_file", {"path": "x1.txt"})], [("read_file", {"path": "x2.txt"})],
             [("list_dir", {"path": "."})], [("read_file", {"path": "x3.txt"})],
             [("grep", {"pattern": "adiós", "path": "."})], "hecho"]
    ag, g = agente(pasos, tmp_path)
    assert ag.turno("x") == "hecho"
    assert not any("pasos sin avanzar" in x for x in textos_tool(ag))


def test_aviso_aprender_tras_costar_y_funcionar(tmp_path):
    (tmp_path / "bueno.txt").write_text("contenido", encoding="utf-8")
    pasos = [[("read_file", {"path": f"malo{i}.txt"})] for i in range(3)] + [[("read_file", {"path": "bueno.txt"})], "ok"]
    ag, g = agente(pasos, tmp_path)
    ag.turno("x")
    t = textos_tool(ag)
    assert "skill(action='save')" in t[3]
    assert "skill(action='save')" not in "".join(t[:3])


def test_sin_aviso_aprender_si_uso_una_habilidad(tmp_path):
    (tmp_path / "bueno.txt").write_text("contenido", encoding="utf-8")
    pasos = ([[("skill", {"action": "list"})]] + [[("read_file", {"path": f"malo{i}.txt"})] for i in range(3)]
             + [[("read_file", {"path": "bueno.txt"})], "ok"])
    ag, g = agente(pasos, tmp_path)
    ag.turno("x")
    assert not any("skill(action='save')" in x for x in textos_tool(ag))


def test_ediciones_parecidas_que_salen_bien_no_cuentan_como_atasco(tmp_path):
    f = tmp_path / "c.py"
    f.write_text("a = 1\nb = 2\nc = 3\nd = 4\n", encoding="utf-8")
    pasos = [[("read_file", {"path": "c.py"})]] + [
        [("edit_file", {"path": "c.py", "old_string": f"{v} = {i}", "new_string": f"{v} = {i}0"})]
        for i, v in enumerate("abcd", 1)] + ["listo"]
    ag, g = agente(pasos, tmp_path)
    assert ag.turno("x") == "listo"
    assert not any("sin avanzar" in x for x in textos_tool(ag))
    assert f.read_text(encoding="utf-8") == "a = 10\nb = 20\nc = 30\nd = 40\n"


# ------------------------------------------------------------------ respuestas en blanco
def test_respuesta_en_blanco_recibe_empujon(tmp_path):
    pasos = [[("todo", {"items": [{"text": "x", "status": "pending"}]})], "", "Ya está: la ventana muestra X."]
    ag, g = agente(pasos, tmp_path)
    assert ag.turno("haz algo") == "Ya está: la ventana muestra X."
    assert any("salido en blanco" in str(m.get("content")) for m in ag.mensajes if m["role"] == "user")


def test_en_blanco_no_entra_en_bucle(tmp_path):
    pasos = [[("todo", {"items": [{"text": "x", "status": "pending"}]})], "", "", "", ""]
    ag, g = agente(pasos, tmp_path)
    assert ag.turno("x") == ""
    assert len(g.vistos) == 4, "como mucho 2 empujones por turno"


def test_en_blanco_en_el_primer_paso_no_empuja(tmp_path):
    ag, g = agente([""], tmp_path)
    ag.turno("x")
    assert len(g.vistos) == 1


# ------------------------------------------------------------------ presence_penalty
def test_presence_penalty_de_los_ajustes_se_envia():
    ag, g = agente(["hola"], ".")
    ag.aj.presence_penalty = 1.5
    ag.turno("hola")
    assert g.kwargs[0]["presence_penalty"] == 1.5

    enviado = {}

    class Resp:
        status_code = 200
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def iter_lines(self): return iter(["data: [DONE]"])

    class Http:
        def stream(self, metodo, url, json=None):
            enviado.update(json)
            return Resp()

    c = Cliente("http://x/v1", "m")
    c.http = Http()
    c.chat([{"role": "user", "content": "x"}], None, presence_penalty=1.5)
    assert enviado["presence_penalty"] == 1.5
    enviado.clear()
    c.chat([{"role": "user", "content": "x"}], None)
    assert "presence_penalty" not in enviado, "a 0 no se envía (servidores que no lo entiendan)"


# ------------------------------------------------------------------ carpeta de admin
@pytest.mark.skipif(os.name != "nt", reason="solo Windows")
def test_carpeta_admin_hereda_permisos():
    """mkdtemp (Python 3.13+) la protege con «solo propietario» y el PowerShell elevado escribe archivos que luego
    no se pueden leer. La nuestra debe heredar los permisos de %TEMP%."""
    import shutil
    from duende.tools.terminal import carpeta_admin
    c = carpeta_admin()
    try:
        assert c.is_dir() and c.name.startswith("duende-admin-")
        r = subprocess.run(["powershell", "-NoProfile", "-Command", f"(Get-Acl -LiteralPath '{c}').AreAccessRulesProtected"],
                           capture_output=True, text=True, timeout=60)
        assert r.stdout.strip() == "False", r.stdout + r.stderr
    finally:
        shutil.rmtree(c, ignore_errors=True)


# ------------------------------------------------------------------ edit_file tolerante
def _editar(tmp_path, contenido, args):
    from duende.tools.archivos import EditarArchivo
    f = tmp_path / "f.py"
    f.write_bytes(contenido.encode("utf-8"))
    ctx = Contexto(cwd=tmp_path, plataforma="windows")
    ctx.datos["leidos"] = {str(f.resolve())}
    res = EditarArchivo().ejecutar({"path": "f.py", **args}, ctx)
    return res, f.read_bytes().decode("utf-8")


def test_edit_acepta_numeros_de_linea_de_read_file(tmp_path):
    res, txt = _editar(tmp_path, "def a():\n    return 1\n\nx = 2\n",
                       {"old_string": "     1\tdef a():\n     2\t    return 1", "new_string": "     1\tdef a():\n     2\t    return 5"})
    assert not res.error, res.texto
    assert txt == "def a():\n    return 5\n\nx = 2\n"


def test_edit_acepta_espacios_finales_y_crlf(tmp_path):
    res, txt = _editar(tmp_path, "uno  \r\ndos\r\ntres\r\n", {"old_string": "uno\ndos", "new_string": "UNO\nDOS"})
    assert not res.error, res.texto
    assert txt == "UNO\r\nDOS\r\ntres\r\n"


def test_edit_flexible_no_adivina_si_hay_dos_sitios(tmp_path):
    res, txt = _editar(tmp_path, "a \nb\na\nb\n", {"old_string": "a  \nb", "new_string": "z"})
    assert res.error


# ------------------------------------------------------------------ windows(open, admin) y prompt
def test_windows_tiene_admin_y_avisa_de_uipi():
    from duende.tools import POR_NOMBRE
    w = POR_NOMBRE["windows"]
    assert "admin" in w.parametros["properties"]
    assert "run_command(admin=true)" in w.descripcion


def test_prompt_incluye_metodo_y_regla_admin():
    from duende import prompt
    p = prompt.construir(Path("."), "windows", con_habilidades=False)
    assert "Cómo resolver algo que no sabes hacer" in p
    assert "falla 2 veces" in p
    assert "No abras una terminal de administrador para escribir" in p


# ------------------------------------------------------------------ shells persistentes
@pytest.fixture
def shells_ctx(tmp_path):
    from duende.tools.shells import cerrar_todas
    ctx = Contexto(cwd=tmp_path, plataforma="windows")
    yield ctx
    cerrar_todas(ctx)


@pytest.mark.skipif(os.name != "nt", reason="solo Windows")
def test_shell_powershell_conserva_estado_y_da_codigo(shells_ctx):
    from duende.tools import POR_NOMBRE
    sh = POR_NOMBRE["shell"]
    assert not sh.ejecutar({"action": "start"}, shells_ctx).error
    sh.ejecutar({"action": "send", "id": "s1", "input": "$v = 41; cd ..; $d = (Get-Location).Path"}, shells_ctx)
    r = sh.ejecutar({"action": "send", "id": "s1", "input": "$v + 1\n$d -eq (Get-Location).Path"}, shells_ctx)
    assert "42" in r.texto and "True" in r.texto and "[código de salida 0]" in r.texto
    assert "[código de salida 1]" in sh.ejecutar({"action": "send", "id": "s1", "input": "Get-Itemm x"}, shells_ctx).texto
    assert "[código de salida 3]" in sh.ejecutar({"action": "send", "id": "s1", "input": "cmd /c exit 3"}, shells_ctx).texto


@pytest.mark.skipif(os.name != "nt", reason="solo Windows")
def test_shell_contestar_pregunta_y_orden_larga(shells_ctx):
    from duende.tools import POR_NOMBRE
    sh = POR_NOMBRE["shell"]
    sh.ejecutar({"action": "start"}, shells_ctx)
    t = time.time()
    r = sh.ejecutar({"action": "send", "id": "s1", "input": "$n = Read-Host 'nombre'; \"hola $n\""}, shells_ctx)
    assert time.time() - t < 4, "no se bloquea esperando a que alguien escriba"
    assert "nombre:" in r.texto and "sigue en marcha" in r.texto
    ocupada = sh.ejecutar({"action": "send", "id": "s1", "input": "Get-Date"}, shells_ctx)
    assert ocupada.error and "raw=true" in ocupada.texto, "no mete otra orden en una pregunta pendiente"
    r = sh.ejecutar({"action": "send", "id": "s1", "input": "Duende", "raw": True}, shells_ctx)
    r2 = sh.ejecutar({"action": "read", "id": "s1", "timeout": 2}, shells_ctx)
    junto = r.texto + r2.texto
    assert "hola Duende" in junto and "__DUENDE_FIN" not in junto
    assert not sh.ejecutar({"action": "send", "id": "s1", "input": "'libre'"}, shells_ctx).error


def _esperar_aviso(ctx, segundos):
    from duende import fondo
    fin = time.time() + segundos
    while time.time() < fin:
        av = fondo.vigilante(ctx).sacar()
        if av:
            return av
        time.sleep(0.2)
    return []


@pytest.mark.skipif(os.name != "nt", reason="solo Windows")
def test_shell_orden_larga_vuelve_y_avisa_al_acabar(shells_ctx):
    from duende import fondo
    from duende.tools import POR_NOMBRE
    sh = POR_NOMBRE["shell"]
    sh.ejecutar({"action": "start"}, shells_ctx)
    r = sh.ejecutar({"action": "send", "id": "s1", "input": "Start-Sleep 8; 'tarde'"}, shells_ctx)
    assert "sigue en marcha" in r.texto
    av = _esperar_aviso(shells_ctx, 12)
    assert av and av[0]["tipo"] == "shell" and av[0]["evento"] == "fin" and av[0]["codigo"] == 0
    assert "tarde" in fondo.texto_para_modelo(av) and "terminó la orden" in fondo.resumen(av[0])


@pytest.mark.skipif(os.name != "nt", reason="solo Windows")
def test_shell_listen_avisa_de_salida_nueva(shells_ctx):
    from duende.tools import POR_NOMBRE
    sh = POR_NOMBRE["shell"]
    sh.ejecutar({"action": "start", "listen": True}, shells_ctx)
    sh.ejecutar({"action": "send", "id": "s1", "input": "Start-Job { } | Out-Null; 'ya'"}, shells_ctx)
    s = shells_ctx.datos["shells"]["s1"]
    s.escribir("Start-Sleep 1; 'algo nuevo'\n")   # salida que llega sin que Duende la pida (como si escribiera alguien)
    av = _esperar_aviso(shells_ctx, 8)
    assert av and av[0]["evento"] == "salida" and "algo nuevo" in av[0]["salida"]


def test_consola_visible_apunta_lo_que_escribe_el_usuario(tmp_path):
    """El anfitrión de la ventana visible, sin ventana: lo que llega por su teclado (stdin) va a la shell y al log
    marcado como del usuario; lo que manda Duende por la carpeta de entrada también se ejecuta."""
    import json as _json
    log, entrada = tmp_path / "salida.log", tmp_path / "entrada"
    entrada.mkdir()
    consola = RAIZ / "duende" / "consola.py"
    p = subprocess.Popen([sys.executable, "-X", "utf8", str(consola), "--log", str(log), "--entrada", str(entrada), "--",
                          sys.executable, "-u", "-c", "n = input('nombre: '); print('Has introducido:', n); "
                          "print('orden:', input())"],
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    time.sleep(1.5)
    p.stdin.write("Lucía\n".encode()); p.stdin.flush()
    time.sleep(1)
    (entrada / "1.json").write_text(_json.dumps({"linea": "de duende\n", "mostrar": "de duende"}), encoding="utf-8")
    fin = time.time() + 10
    while time.time() < fin and "orden: de duende" not in log.read_text(encoding="utf-8", errors="replace"):
        time.sleep(0.2)
    texto = log.read_text(encoding="utf-8", errors="replace")
    p.kill()
    assert "⟪usuario⟫ Lucía" in texto and "Has introducido: Lucía" in texto and "orden: de duende" in texto


def test_shell_python_repl(shells_ctx):
    from duende.tools import POR_NOMBRE
    sh = POR_NOMBRE["shell"]
    sh.ejecutar({"action": "start", "type": "python"}, shells_ctx)
    sh.ejecutar({"action": "send", "id": "s1", "input": "x = 6 * 7"}, shells_ctx)
    assert "42" in sh.ejecutar({"action": "send", "id": "s1", "input": "print(x)"}, shells_ctx).texto
    assert "s1" in sh.ejecutar({"action": "list"}, shells_ctx).texto
    assert not sh.ejecutar({"action": "close", "id": "s1"}, shells_ctx).error
    assert sh.ejecutar({"action": "send", "id": "s1", "input": "1"}, shells_ctx).error


# ------------------------------------------------------------------ comando largo -> segundo plano (no se mata)
@pytest.mark.skipif(os.name != "nt", reason="solo Windows")
def test_comando_que_pasa_del_limite_sigue_en_segundo_plano(tmp_path):
    from duende.tools.terminal import Ejecutar, Procesos
    ctx = Contexto(cwd=tmp_path, plataforma="windows")
    r = Ejecutar().ejecutar({"command": "Write-Output 'empiezo'; Start-Sleep 4; Write-Output 'acabado'", "timeout": 2}, ctx)
    assert not r.error and "segundo plano SIN pararlo" in r.texto and "p1" in r.texto
    w = Procesos().ejecutar({"action": "wait", "id": "p1", "timeout": 30}, ctx)
    assert "acabado" in w.texto and "terminado con código 0" in w.texto


@pytest.mark.skipif(os.name != "nt", reason="solo Windows")
def test_comando_rapido_sigue_igual_y_no_deja_logs(tmp_path):
    import glob
    from duende.tools.terminal import Ejecutar
    ctx = Contexto(cwd=tmp_path, plataforma="windows")
    antes = set(glob.glob(os.path.join(os.environ["TEMP"], f"duende-{os.getpid()}-*.log")))
    r = Ejecutar().ejecutar({"command": "Write-Output 'ñandú'; exit 2"}, ctx)
    assert "ñandú" in r.texto and "[código de salida 2" in r.texto and r.error
    assert set(glob.glob(os.path.join(os.environ["TEMP"], f"duende-{os.getpid()}-*.log"))) == antes


# ------------------------------------------------------------------ cerrar shells
def test_close_all_y_reiniciar_cierran(tmp_path):
    from duende.tools import POR_NOMBRE
    sh = POR_NOMBRE["shell"]
    ag, g = agente([], tmp_path)
    ctx = ag.ctx
    sh.ejecutar({"action": "start", "type": "python"}, ctx)
    sh.ejecutar({"action": "start", "type": "python"}, ctx)
    procs = [s.proc for s in ctx.datos["shells"].values()]
    r = sh.ejecutar({"action": "close", "id": "all"}, ctx)
    assert "2 abiertas" in r.texto and all(p.wait(timeout=10) is not None for p in procs)
    sh.ejecutar({"action": "start", "type": "python"}, ctx)
    p = ctx.datos["shells"]["s1"].proc
    ag.reiniciar()
    assert p.wait(timeout=10) is not None and not ctx.datos.get("shells")


def test_shell_oculta_inactiva_se_cierra_sola(tmp_path, monkeypatch):
    from duende.tools import POR_NOMBRE, shells
    monkeypatch.setattr(shells, "INACTIVA", 1)
    sh = POR_NOMBRE["shell"]
    ctx = Contexto(cwd=tmp_path, plataforma="windows")
    sh.ejecutar({"action": "start", "type": "python"}, ctx)
    ctx.datos["shells"]["s1"].proc.wait(timeout=10)
    r = sh.ejecutar({"action": "send", "id": "s1", "input": "1"}, ctx)
    assert r.error and "sin usarse" in r.texto


def test_al_salir_de_duende_no_quedan_shells(tmp_path):
    codigo = ("import sys; sys.path.insert(0, r'%s'); from pathlib import Path; from duende.tools import POR_NOMBRE, Contexto; "
              "ctx = Contexto(cwd=Path('.'), plataforma='windows'); POR_NOMBRE['shell'].ejecutar({'action': 'start', 'type': 'python'}, ctx); "
              "print(ctx.datos['shells']['s1'].proc.pid)") % RAIZ
    pid = int(subprocess.run([sys.executable, "-c", codigo], capture_output=True, text=True, timeout=60).stdout.strip())
    import psutil
    time.sleep(1)
    assert not psutil.pid_exists(pid) or psutil.Process(pid).status() == psutil.STATUS_ZOMBIE
