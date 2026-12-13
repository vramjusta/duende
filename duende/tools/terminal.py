"""Terminal: ejecutar comandos (PowerShell o bash) y procesos en segundo plano."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

from .base import Contexto, Herramienta, Resultado, recortar

PELIGROSOS = [
    (r"\brm\s+(-[a-z]*r[a-z]*f|-[a-z]*f[a-z]*r)\b", "borra carpetas sin preguntar (rm -rf)"),
    (r"\bRemove-Item\b.*-Recurse", "borra carpetas (Remove-Item -Recurse)"),
    (r"\b(rmdir|rd)\s+/s", "borra carpetas (rmdir /s)"),
    (r"\bdel\s+/[sq]", "borra archivos en masa (del /s)"),
    (r"\bformat(-volume)?\s+[a-z]:?", "formatea un disco"),
    (r"\b(diskpart|mkfs|dd\s+if=)", "toca discos a bajo nivel"),
    (r"\b(shutdown|Stop-Computer|Restart-Computer)\b", "apaga o reinicia el PC"),
    (r"\bgit\s+push\b.*(--force|-f\b)", "git push forzado"),
    (r"\bgit\s+(reset\s+--hard|clean\s+-[a-z]*f)", "descarta cambios de git"),
    (r"\breg\s+(delete|add)\b|Remove-ItemProperty|Set-ItemProperty\s+.*HKLM", "cambia el registro de Windows"),
    (r"\bSet-ExecutionPolicy\b|\bbcdedit\b|\bcipher\s+/w", "cambia la seguridad o el arranque"),
    (r"\b(Stop-Process|taskkill)\b.*(-Force|/f)", "mata procesos a la fuerza"),
    (r"\bnet\s+user\b|\bUninstall-Package\b|\bwinget\s+uninstall\b|\bmsiexec\s+/x", "desinstala o cambia usuarios"),
    (r"\bcurl\b.*\|\s*(sh|bash|iex)|\biwr\b.*\|\s*iex|Invoke-Expression", "ejecuta código descargado"),
    (r"(^|[;&|(]\s*)(Remove-Item|rm|del|erase|ri|rmdir|unlink)\s", "borra archivos"),
]

GIT_BASH = [r"C:\Program Files\Git\bin\bash.exe", r"C:\Program Files\Git\usr\bin\bash.exe"]


def bash_exe() -> str | None:
    if os.name != "nt":
        return shutil.which("bash")
    for p in GIT_BASH:
        if Path(p).exists():
            return p
    return shutil.which("bash")


def powershell_exe() -> str | None:
    return shutil.which("pwsh") or shutil.which("powershell")


def comando(shell: str, cmd: str) -> list[str]:
    if shell == "bash":
        exe = bash_exe()
        if not exe:
            raise RuntimeError("no hay bash en este equipo")
        return [exe, "-lc", cmd] if os.name != "nt" else [exe, "-c", cmd]
    exe = powershell_exe()
    if not exe:
        raise RuntimeError("no hay PowerShell en este equipo")
    prefijo = "$ProgressPreference='SilentlyContinue'; [Console]::OutputEncoding=[Text.Encoding]::UTF8; $OutputEncoding=[Text.Encoding]::UTF8; "
    return [exe, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", prefijo + cmd]


ESPERA_UAC = 180   # segundos para aceptar la ventana de administrador de Windows


def _ps(texto: str) -> str:
    """Texto entre comillas simples de PowerShell."""
    return "'" + str(texto).replace("'", "''") + "'"


def carpeta_admin() -> Path:
    """Carpeta para el intercambio con el proceso elevado.

    No vale tempfile.mkdtemp: desde Python 3.13 en Windows la crea con una ACL de «solo el propietario», y lo que
    escribe el PowerShell elevado (propietario: Administradores) no lo podría leer el Duende normal
    (PermissionError). Con mkdir normal hereda los permisos de %TEMP%, que dan control total al usuario.
    """
    import tempfile
    import uuid
    carpeta = Path(tempfile.gettempdir()) / f"duende-admin-{uuid.uuid4().hex[:12]}"
    carpeta.mkdir(parents=True)
    return carpeta


def ejecutar_como_admin(cmd: str, shell: str, cwd: Path, limite: int, cancelado,
                        _verbo: str = "runas") -> tuple[str, int | None, str]:
    """Ejecuta cmd con permisos de administrador. Windows saca su ventana de «¿Permitir cambios?» (UAC) y el
    usuario decide. La salida vuelve por archivos temporales (un proceso elevado no puede devolverla por tubería).

    Devuelve (estado, código, salida); estado: ok | rechazado | sin_respuesta | limite | cancelado | error.
    """
    import ctypes
    from ctypes import wintypes

    carpeta = carpeta_admin()
    salida, codigo, anulado = carpeta / "salida.txt", carpeta / "codigo.txt", carpeta / "anulado"
    if shell == "bash":
        exe = bash_exe()
        if not exe:
            return "error", None, "no hay bash en este equipo"
        interior = f"& {_ps(exe)} -c {_ps(cmd)}"
    else:
        # el comando va en su propio PowerShell (como un run_command normal): así un «exit» del comando no corta
        # la captura, y las comillas no se rompen (va codificado)
        import base64
        prefijo = ("$ProgressPreference='SilentlyContinue'; [Console]::OutputEncoding=[Text.Encoding]::UTF8; "
                   "$OutputEncoding=[Text.Encoding]::UTF8; ")
        codificado = base64.b64encode((prefijo + cmd).encode("utf-16-le")).decode()
        interior = f"& powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -EncodedCommand {codificado}"
    script = (
        f"if (Test-Path -LiteralPath {_ps(anulado)}) {{ exit 0 }}\n"   # aceptaron tarde: ya no se ejecuta
        "$ErrorActionPreference = 'Continue'\n$ProgressPreference = 'SilentlyContinue'\n"
        "[Console]::OutputEncoding = [Text.Encoding]::UTF8\n"
        f"Set-Location -LiteralPath {_ps(cwd)}\n"
        "$codigo = 0\n"
        "try {\n"
        # los errores, como texto (PowerShell 5.1 envuelve cada línea de stderr en un ErrorRecord con mucho ruido)
        f"  {interior} *>&1 | ForEach-Object {{ if ($_ -is [System.Management.Automation.ErrorRecord]) "
        f"{{ $_.Exception.Message }} else {{ $_ }} }} | Out-File -LiteralPath {_ps(salida)} -Encoding utf8 -Width 4096\n"
        "  if ($LASTEXITCODE) { $codigo = $LASTEXITCODE }\n"
        "} catch {\n"
        f"  $_ | Out-File -LiteralPath {_ps(salida)} -Encoding utf8 -Append -Width 4096\n"
        "  $codigo = 1\n"
        "}\n"
        f"Set-Content -LiteralPath {_ps(codigo)} -Value $codigo -Encoding ascii\n"
    )
    archivo = carpeta / "orden.ps1"
    archivo.write_text(script, encoding="utf-8-sig")   # con BOM: PowerShell 5.1 lee bien acentos y ñ

    class INFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("fMask", ctypes.c_ulong), ("hwnd", wintypes.HWND),
                    ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR), ("lpParameters", wintypes.LPCWSTR),
                    ("lpDirectory", wintypes.LPCWSTR), ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE),
                    ("lpIDList", ctypes.c_void_p), ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY),
                    ("dwHotKey", wintypes.DWORD), ("hIconOrMonitor", wintypes.HANDLE), ("hProcess", wintypes.HANDLE)]

    info = INFO()
    info.cbSize = ctypes.sizeof(INFO)
    info.fMask = 0x00000040                      # SEE_MASK_NOCLOSEPROCESS: queremos esperar a que acabe
    info.hwnd = ctypes.windll.user32.GetForegroundWindow()   # la ventana de Windows sale delante de lo que estés usando
    info.lpVerb = _verbo                         # "runas" = pedir administrador ("open" solo en pruebas)
    info.lpFile = "powershell.exe"
    info.lpParameters = f'-NoProfile -ExecutionPolicy Bypass -NonInteractive -File "{archivo}"'
    info.lpDirectory = str(cwd)
    info.nShow = 0                               # SW_HIDE: sin ventana negra de PowerShell
    shell32, kernel32 = ctypes.windll.shell32, ctypes.windll.kernel32
    shell32.ShellExecuteExW.argtypes = [ctypes.POINTER(INFO)]
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]

    # ShellExecuteEx se queda esperando hasta que el usuario contesta la ventana: en un hilo, para poder cortar
    resultado: dict = {}

    def lanzar():
        ok = shell32.ShellExecuteExW(ctypes.byref(info))
        resultado["ok"] = bool(ok)
        resultado["error"] = 0 if ok else ctypes.GetLastError()

    hilo = threading.Thread(target=lanzar, daemon=True)
    hilo.start()
    inicio = time.time()
    try:
        while hilo.is_alive():
            if cancelado():
                anulado.write_text("1")
                return "cancelado", None, ""
            if time.time() - inicio > ESPERA_UAC:
                anulado.write_text("1")
                return "sin_respuesta", None, ""
            hilo.join(0.2)
        if not resultado.get("ok"):
            if resultado.get("error") == 1223:   # ERROR_CANCELLED: pulsó «No»
                return "rechazado", None, ""
            return "error", None, f"Windows no pudo lanzarlo como administrador (error {resultado.get('error')})"
        proceso = info.hProcess
        empezado = time.time()
        estado = "ok"
        try:
            while kernel32.WaitForSingleObject(proceso, 200) == 0x102:   # WAIT_TIMEOUT
                if cancelado() or time.time() - empezado > limite:
                    estado = "cancelado" if cancelado() else "limite"
                    kernel32.TerminateProcess(proceso, 1)
                    break
        finally:
            kernel32.CloseHandle(proceso)
        try:
            texto = salida.read_text(encoding="utf-8-sig", errors="replace").strip() if salida.exists() else ""
        except OSError as e:
            texto = f"(el comando se ejecutó como administrador, pero no pude leer su salida: {e})"
        try:
            num = int(codigo.read_text(encoding="ascii").strip()) if codigo.exists() else None
        except (ValueError, OSError):
            num = None
        return estado, num, texto
    finally:
        if not hilo.is_alive():
            shutil.rmtree(carpeta, ignore_errors=True)


def archivo_log(ctx, etiqueta: str = "") -> Path:
    etiqueta = etiqueta or f"c{int(time.time() * 1000) % 10**8}"
    return Path(os.environ.get("TEMP", "/tmp")) / f"duende-{os.getpid()}-{id(ctx) % 100000}-{etiqueta}.log"


def _borrar(p: Path) -> None:
    try:
        p.unlink()
    except OSError:
        pass


def matar_arbol(pid: int) -> None:
    try:
        import psutil
        padre = psutil.Process(pid)
        for h in padre.children(recursive=True):
            h.kill()
        padre.kill()
    except Exception:
        pass


class Ejecutar(Herramienta):
    nombre = "run_command"
    descripcion = (
        "Run a shell command and get its output (stdout+stderr) and exit code. "
        "shell='powershell' (default on Windows) or 'bash' (Git Bash on Windows, default on Linux). "
        "Runs in the working directory; a command that is only 'cd <dir>' changes it for later commands. "
        "For servers or long jobs (builds, installs, downloads, tests) use background=true: it returns at once and you get "
        "an automatic notice when it ends (and as soon as its output matches `watch`, e.g. 'Listening on|ready' for a "
        "server), so do NOT keep checking it: carry on with something else, or end your answer telling the user you "
        "will let them know. Use process(action='wait') only if you need the result before you can continue. "
        "If a normal command takes longer than `timeout`, it is NOT killed: it moves to the background by itself and you "
        "get its id and log file, like background=true. Its output always goes to a log file you can read_file/grep. "
        "Never run interactive programs that wait for keyboard input here; for those, or for several commands in the "
        "same session (venv, cd, variables, ssh, REPL), use the shell tool. "
        "admin=true runs it as administrator: Windows shows the user a window to allow it (UAC) and they must click "
        "Yes. Use it only when the command needs admin rights (system-wide installs, services, HKLM registry, system "
        "folders, drivers, firewall, powercfg...) or after it failed with 'Access denied' / 'requires elevation'."
    )
    parametros = {
        "type": "object",
        "properties": {
            "command": {"type": "string", "description": "The command to run."},
            "shell": {"type": "string", "enum": ["powershell", "bash"], "description": "Which shell."},
            "timeout": {"type": "integer", "description": "Seconds to wait before moving it to the background (it keeps running). Default 120, max 1800."},
            "background": {"type": "boolean", "description": "Start it in the background and return at once."},
            "watch": {"type": "string", "description": "With background=true: also notify you as soon as its output "
                                                       "matches this (case-insensitive regex or plain text), e.g. "
                                                       "'Listening on|ready' or 'error'."},
            "notify": {"type": "boolean", "description": "With background=true: notify you when it ends. Default true."},
            "admin": {"type": "boolean", "description": "Run as administrator (the user accepts a Windows window)."},
        },
        "required": ["command"],
    }

    def resumen(self, args):
        return ("(como administrador) " if args.get("admin") else "") + str(args.get("command", ""))

    def peligro(self, args, ctx):
        cmd = args.get("command", "")
        for patron, motivo in PELIGROSOS:
            if re.search(patron, cmd, re.I):
                return motivo
        return None

    def ejecutar(self, args, ctx: Contexto) -> Resultado:
        cmd = args["command"].strip()
        shell = args.get("shell") or ("powershell" if ctx.plataforma == "windows" else "bash")
        # cd puro: cambia la carpeta de trabajo
        m = re.fullmatch(r"(?:cd|Set-Location|sl|chdir)\s+(.+)", cmd, re.I)
        if m and not re.search(r"[;&|\n]", m.group(1)):
            destino = ctx.ruta(m.group(1).strip().strip("'\""))
            if destino.is_dir():
                ctx.cwd = destino
                return Resultado(f"Carpeta de trabajo: {destino}")
            return Resultado(f"Error: no existe la carpeta {destino}", error=True)
        m = re.match(r"(?:cd|Set-Location|chdir)\s+(\"[^\"]+\"|'[^']+'|[^;&|]+?)\s*(?:;|&&)\s*(.+)$", cmd, re.I | re.S)
        if m:
            destino = ctx.ruta(m.group(1).strip().strip("'\""))
            if destino.is_dir():
                ctx.cwd = destino
                cmd = m.group(2)
        try:
            argv = comando(shell, cmd)
        except RuntimeError as e:
            return Resultado(f"Error: {e}", error=True)
        entorno = os.environ.copy()
        entorno.setdefault("PYTHONIOENCODING", "utf-8")
        entorno["GIT_PAGER"] = "cat"
        entorno["PAGER"] = "cat"
        entorno.update(ctx.datos.get("entorno_extra", {}))
        limite = max(1, min(1800, int(args.get("timeout") or 120)))
        if args.get("admin"):
            return self._admin(cmd, shell, ctx, limite)
        if args.get("background"):
            return self._fondo(argv, cmd, ctx, entorno, args.get("watch"), args.get("notify", True) is not False)
        inicio = time.time()
        # La salida va a un archivo (no a una tubería): así, si pasa del límite, el proceso puede seguir en segundo
        # plano tal cual, sin matarlo ni perder lo que lleva (como hace Claude Code con los comandos largos).
        log = archivo_log(ctx)
        try:
            with open(log, "wb") as f:
                p = subprocess.Popen(argv, cwd=str(ctx.cwd), stdout=f, stderr=subprocess.STDOUT,
                                     stdin=subprocess.DEVNULL, env=entorno,
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError as e:
            return Resultado(f"Error al lanzar: {e}", error=True)
        while p.poll() is None:
            if ctx.datos.get("cancelar"):
                matar_arbol(p.pid)
                salida = decodificar(log.read_bytes()).strip() if log.exists() else ""
                _borrar(log)
                return Resultado(recortar(salida, 20000) + "\n\n[Proceso detenido: cancelado.]", error=True)
            if time.time() - inicio > limite:
                if args.get("notify") is False:   # pidió explícitamente que no siguiera solo
                    matar_arbol(p.pid)
                    salida = decodificar(log.read_bytes()).strip() if log.exists() else ""
                    _borrar(log)
                    return Resultado(recortar(salida, 20000) + f"\n\n[Proceso detenido: pasó el límite de {limite} s.]",
                                     error=True)
                return self._a_fondo(p, log, cmd, ctx, inicio, limite)
            time.sleep(0.05)
        salida = decodificar(log.read_bytes()).strip() if log.exists() else ""
        _borrar(log)
        dur = time.time() - inicio
        codigo = p.returncode
        texto = recortar(salida, 30000) if salida else "(sin salida)"
        texto += f"\n\n[código de salida {codigo}, {dur:.1f} s]"
        return Resultado(texto, error=codigo != 0)

    def _admin(self, cmd: str, shell: str, ctx: Contexto, limite: int) -> Resultado:
        if os.name != "nt":
            return Resultado("Error: admin=true solo funciona en Windows; en Linux usa sudo.", error=True)
        inicio = time.time()
        estado, codigo, salida = ejecutar_como_admin(cmd, shell, ctx.cwd, limite, lambda: bool(ctx.datos.get("cancelar")))
        dur = time.time() - inicio
        if estado == "rechazado":
            return Resultado("El usuario NO ha dado permiso de administrador (pulsó «No» en la ventana de Windows). "
                             "No lo repitas: sigue sin administrador o pregúntale qué prefiere.", error=True)
        if estado == "sin_respuesta":
            return Resultado(f"Nadie ha contestado la ventana de administrador de Windows en {ESPERA_UAC} s (puede que el "
                             "usuario no esté delante del PC). No se ha ejecutado nada. Díselo y que lo pida cuando esté.",
                             error=True)
        if estado == "cancelado":
            return Resultado("Cancelado por el usuario.", error=True)
        if estado == "error":
            return Resultado(f"Error: {salida}", error=True)
        texto = recortar(decodificar(salida.encode("utf-8")), 30000) if salida else "(sin salida)"
        if estado == "limite":
            return Resultado(texto + f"\n\n[Proceso de administrador detenido: pasó el límite de {limite} s.]", error=True)
        texto += f"\n\n[código de salida {codigo if codigo is not None else '?'}, {dur:.1f} s, como administrador]"
        return Resultado(texto, error=bool(codigo))

    def _a_fondo(self, p, log: Path, cmd: str, ctx: Contexto, inicio: float, limite: int) -> Resultado:
        """Un comando normal que pasa del límite NO se mata: sigue en segundo plano y se avisa al acabar."""
        from .. import fondo
        procesos = ctx.datos.setdefault("procesos", {})
        pid_local = f"p{len(procesos) + 1}"
        info = {"proc": p, "log": log, "cmd": cmd, "inicio": inicio, "avisar": True, "patron": None,
                "texto_patron": "", "patron_visto": False, "fin_visto": False}
        procesos[pid_local] = info
        fondo.vigilante(ctx).vigilar(pid_local, info)
        hasta_ahora = decodificar(log.read_bytes())[-3000:] if log.exists() else ""
        return Resultado(
            f"[Tardaba más de {limite} s, así que lo he pasado a segundo plano SIN pararlo: es el proceso {pid_local} "
            f"(pid {p.pid}). Su salida se sigue escribiendo en {log}. Te llegará un aviso automático cuando termine: "
            f"no lo vayas mirando. Mientras, sigue con otra cosa o dile al usuario que está en marcha. Para leer la "
            f"salida usa process(action='output', id='{pid_local}') o read_file/grep sobre ese archivo; para esperarlo, "
            f"process(action='wait'); para pararlo, process(action='kill').]\n"
            f"Salida hasta ahora:\n{hasta_ahora.strip() or '(nada aún)'}")

    def _fondo(self, argv, cmd, ctx: Contexto, entorno, watch: str | None = None, avisar: bool = True) -> Resultado:
        from .. import fondo
        procesos = ctx.datos.setdefault("procesos", {})
        pid_local = f"p{len(procesos) + 1}"
        log = archivo_log(ctx, pid_local)
        with open(log, "wb") as f:   # el hijo se queda con su copia del archivo; la nuestra se cierra ya
            p = subprocess.Popen(argv, cwd=str(ctx.cwd), stdout=f, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                 env=entorno, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        info = {"proc": p, "log": log, "cmd": cmd, "inicio": time.time(), "avisar": avisar,
                "patron": fondo.patron(watch), "texto_patron": str(watch or "").strip()}
        procesos[pid_local] = info
        time.sleep(1.5)
        primero = decodificar(log.read_bytes())[-3000:] if log.exists() else ""
        v = fondo.vigilante(ctx)
        terminado = p.poll() is not None
        visto_texto = info["patron"] is not None and fondo.buscar_linea(info["patron"], primero) is not None
        info["patron_visto"] = visto_texto
        info["fin_visto"] = terminado   # lo que ya ha visto aquí no se le vuelve a avisar
        v.vigilar(pid_local, info)
        if terminado:
            estado = f"ya terminó con código {p.returncode}"
        elif avisar or info["patron"] is not None:
            que = []
            if visto_texto:
                que.append(f"«{info['texto_patron']}» ya ha salido")
            elif info["patron"] is not None:
                que.append(f"en cuanto salga «{info['texto_patron']}»")
            if avisar:
                que.append("cuando termine")
            estado = ("sigue en marcha. Te llegará un aviso automático " + " y ".join(que) +
                      ": no hace falta que lo vayas mirando")
        else:
            estado = "sigue en marcha (sin aviso al terminar)"
        return Resultado(f"Proceso {pid_local} (pid {p.pid}) {estado}.\nSalida completa en: {log}\n"
                         f"Primeras líneas:\n{primero or '(nada aún)'}\n"
                         f"process(action='output', id='{pid_local}') para ver más (o grep/read_file sobre el archivo), "
                         f"'wait' para esperarlo.")


class Procesos(Herramienta):
    nombre = "process"
    descripcion = ("Manage background commands started with run_command(background=true): list, output (latest log "
                   "lines), kill, wait (block until it ends or its `watch` text appears, up to `timeout` seconds; only "
                   "when you need the result before continuing, since you are notified automatically anyway).")
    parametros = {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["list", "output", "kill", "wait"]},
            "id": {"type": "string", "description": "Process id like 'p1' (for output/kill/wait)."},
            "timeout": {"type": "integer", "description": "For wait: seconds to wait at most. Default 120, max 600."},
        },
        "required": ["action"],
    }

    def resumen(self, args):
        return " ".join(str(x) for x in (args.get("action"), args.get("id")) if x)

    def ejecutar(self, args, ctx: Contexto) -> Resultado:
        from .. import fondo
        procesos = ctx.datos.setdefault("procesos", {})
        acc = args.get("action")
        if acc == "list":
            if not procesos:
                return Resultado("No hay procesos en segundo plano.")
            filas = []
            for k, v in procesos.items():
                estado = "en marcha" if v["proc"].poll() is None else f"terminado ({v['proc'].returncode})"
                filas.append(f"{k}  pid {v['proc'].pid}  {estado}  {int(time.time() - v['inicio'])} s  {v['cmd'][:80]}")
            return Resultado("\n".join(filas))
        info = procesos.get(args.get("id", ""))
        if not info:
            return Resultado(f"Error: no hay proceso '{args.get('id')}'. Usa action='list'.", error=True)
        pid_local = args.get("id", "")
        v = fondo.vigilante(ctx)
        if acc == "kill":
            v.visto(pid_local)   # lo ha parado él: no hace falta avisarle de que ha terminado
            matar_arbol(info["proc"].pid)
            return Resultado(f"Proceso {pid_local} detenido.")
        nota = ""
        if acc == "wait":
            limite = time.time() + max(1, min(int(args.get("timeout") or 120), 600))
            p = info.get("patron")
            while time.time() < limite and info["proc"].poll() is None and not ctx.datos.get("cancelar"):
                if p is not None and not info.get("patron_visto") and info["log"].exists():
                    linea = fondo.buscar_linea(p, decodificar(info["log"].read_bytes())[-200000:])
                    if linea is not None:
                        v.visto(pid_local, fin=False, texto=True)
                        nota = f"Ha salido «{info.get('texto_patron')}»: {linea}\n"
                        break
                time.sleep(0.5)
            if info["proc"].poll() is None and not nota:
                nota = ("Parado por el usuario mientras esperaba.\n" if ctx.datos.get("cancelar") else
                        "Se acabó el tiempo de espera y sigue en marcha (te avisaré igual cuando termine).\n")
        texto = decodificar(info["log"].read_bytes()) if info["log"].exists() else ""
        if info["proc"].poll() is None:
            estado = f"en marcha desde hace {fondo.duracion(time.time() - info['inicio'])}"
        else:
            estado = f"terminado con código {info['proc'].returncode}"
            v.visto(pid_local)   # ya sabe cómo acabó: sin aviso repetido
        return Resultado(f"[{estado}]\n{nota}" + (recortar(texto[-40000:], 15000) or "(sin salida)"))


def decodificar(b: bytes) -> str:
    for cod in ("utf-8", "cp850", "cp1252"):
        try:
            return b.decode(cod)
        except UnicodeDecodeError:
            continue
    return b.decode("utf-8", "replace")


HERRAMIENTAS = [Ejecutar(), Procesos()]
