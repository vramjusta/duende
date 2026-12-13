"""Shells persistentes en segundo plano: una terminal que sigue viva entre llamadas.

A diferencia de run_command (cada comando en un proceso nuevo) aquí se conserva el estado: la carpeta, las
variables, un venv activado, una sesión de ssh, un REPL de Python... Duende abre una con shell(start), le va
mandando comandos con shell(send) y recibe SOLO la salida nueva.

Dos modos:
- oculta (por defecto): solo la usa Duende.
- visible=true: abre una VENTANA de terminal de verdad (duende/consola.py) que comparten el usuario y Duende: el
  usuario escribe en ella cuando quiera, Duende ve todo (lo que escribe el usuario sale como «⟪usuario⟫ …») y
  también puede mandarle órdenes.

Sin bloquear: si una orden tarda o se queda esperando a que alguien escriba, send vuelve enseguida y Duende puede
seguir hablando con el usuario. Cuando la orden termina (o, con listen=true, cuando sale texto nuevo) le llega un
aviso automático por el mismo camino que los procesos de fondo (fondo.Vigilante.empujar).

Para saber cuándo ha acabado una orden (y con qué código), en PowerShell/bash/cmd cada orden se escribe en un
guion temporal que se ejecuta DENTRO de la sesión (dot-source / source / call) seguido de una marca única en la
misma línea. Así la marca no la «come» un programa que esté pidiendo datos, y las órdenes de varias líneas van
enteras. Con raw=true se escribe tal cual (contestar «S/N», escribir en un REPL o en ssh).
"""
from __future__ import annotations

import atexit
import json
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

from .base import Contexto, Herramienta, Resultado, recortar

MAX_SHELLS = 8
QUIETA = 0.8          # s sin salida nueva para dar por terminada una orden raw / un programa sin marca
ESPERA_QUIETA = 6.0   # s sin salida ni marca: la orden tarda o espera entrada -> send vuelve y avisa luego
ESPERA_PREGUNTA = 1.5 # ídem si lo último parece una pregunta («nombre: », «[S/N]?»)
ESCUCHA_QUIETA = 1.5  # con listen: se avisa cuando la salida nueva lleva este tiempo quieta
TIPOS = ("powershell", "bash", "cmd", "python")
INACTIVA = 20 * 60    # una shell OCULTA sin usar este tiempo (y sin nada en marcha) se cierra sola
ABIERTAS: set = set()  # todas las sesiones vivas de este proceso: se cierran al salir de Duende
MARCA_RE = re.compile(r"__DUENDE_FIN_[0-9a-f]{8}__ ?(-?\d+)?")
PREGUNTA_RE = re.compile(r"[:?>\]]\s*$")


def _decodificar(b: bytes) -> str:
    for cod in ("utf-8", "cp850", "cp1252"):
        try:
            return b.decode(cod)
        except UnicodeDecodeError:
            continue
    return b.decode("utf-8", "replace")


def _limpiar(texto: str, tipo: str) -> str:
    texto = texto.replace("\r\n", "\n")
    texto = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", texto)        # colores ANSI
    # la marca de fin de una orden que acabó más tarde (se vio con read o tras contestar con raw)
    texto = MARCA_RE.sub(lambda m: f"[orden terminada, código de salida {m.group(1) or 0}]", texto)
    if tipo == "cmd":
        texto = re.sub(r"(?m)^[A-Z]:\\[^>\n]*>\s*$", "", texto)  # el prompt de cmd que se cuela
    if tipo == "python":
        texto = re.sub(r"(?m)^(>>> |\.\.\. )+", "", texto)
    return texto.strip("\n")


class Sesion:
    def __init__(self, sid: str, tipo: str, argv: list[str], cwd: Path, entorno: dict, nombre: str = "",
                 visible: bool = False, vigilante=None):
        self.sid, self.tipo, self.nombre, self.visible = sid, tipo, nombre or tipo, visible
        self.carpeta = Path(os.environ.get("TEMP", "/tmp")) / f"duende-shell-{uuid.uuid4().hex[:10]}"
        self.carpeta.mkdir(parents=True, exist_ok=True)
        self.log = self.carpeta / "salida.log"
        self.log.touch()
        self.inicio = time.time()
        self.buffer = bytearray()
        self.leido = 0             # hasta dónde ha visto el modelo
        self.cerrojo = threading.RLock()
        self.ultimo_dato = time.time()
        self.n = 0
        self.vigilante = vigilante
        self.pendiente: dict | None = None   # orden que sigue en marcha tras volver send: {marca, cmd, inicio}
        self.escuchar = False
        self.ocupada = False                 # una llamada de Duende está leyendo ahora: el monitor no toca
        self.aviso_cierre = False
        self.ultimo_uso = time.time()
        self.motivo_cierre = ""
        ABIERTAS.add(self)
        if visible:
            self.entrada = self.carpeta / "entrada"
            self.entrada.mkdir()
            consola = Path(__file__).resolve().parent.parent / "consola.py"
            titulo = f"Duende · {self.sid} · {self.nombre}"
            salto = "\\r\\n" if tipo == "cmd" else "\\n"
            self.proc = subprocess.Popen([sys.executable, "-X", "utf8", str(consola), "--log", str(self.log),
                                          "--entrada", str(self.entrada), "--titulo", titulo, "--salto", salto,
                                          "--", *argv],
                                         cwd=str(cwd), env=entorno, creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
            threading.Thread(target=self._seguir_log, daemon=True).start()
        else:
            self.proc = subprocess.Popen(argv, cwd=str(cwd), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         stderr=subprocess.STDOUT, env=entorno, bufsize=0,
                                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            threading.Thread(target=self._leer_tuberia, daemon=True).start()
        threading.Thread(target=self._monitor, daemon=True).start()

    # ------------------------------------------------------------- salida
    def _anadir(self, b: bytes):
        with self.cerrojo:
            self.buffer += b
            if len(self.buffer) > 4_000_000:          # que no crezca sin fin: se queda con lo último
                quitar = len(self.buffer) - 2_000_000
                del self.buffer[:quitar]
                self.leido = max(0, self.leido - quitar)
            self.ultimo_dato = time.time()

    def _leer_tuberia(self):
        with open(self.log, "ab", buffering=0) as log:
            while True:
                try:
                    b = self.proc.stdout.read1(65536) if hasattr(self.proc.stdout, "read1") else self.proc.stdout.read(4096)
                except (OSError, ValueError):
                    break
                if not b:
                    break
                log.write(b)
                self._anadir(b)

    def _seguir_log(self):
        pos = 0
        while True:
            try:
                with open(self.log, "rb") as f:
                    f.seek(pos)
                    b = f.read()
            except OSError:
                b = b""
            if b:
                pos += len(b)
                self._anadir(b)
            elif not self.viva():
                break
            time.sleep(0.1)

    def viva(self) -> bool:
        return self.proc.poll() is None

    def escribir(self, linea: str, mostrar: str = ""):
        if self.visible:
            self.n += 1
            f = self.entrada / f"{time.time_ns()}-{self.n}.json"
            tmp = f.with_suffix(".tmp")
            tmp.write_text(json.dumps({"linea": linea, "mostrar": mostrar}, ensure_ascii=False), encoding="utf-8")
            tmp.replace(f)
        else:
            self.proc.stdin.write(linea.encode("utf-8"))
            self.proc.stdin.flush()

    def nuevo(self) -> str:
        with self.cerrojo:
            b = bytes(self.buffer[self.leido:])
            self.leido = len(self.buffer)
        return _decodificar(b)

    def mirar(self) -> str:
        with self.cerrojo:
            return _decodificar(bytes(self.buffer[self.leido:]))

    # ------------------------------------------------------------- órdenes
    def orden(self, cmd: str) -> tuple[str, str]:
        """Prepara la línea que ejecuta cmd dentro de la sesión y deja una marca al acabar. Devuelve (línea, marca)."""
        self.n += 1
        marca = f"__DUENDE_FIN_{uuid.uuid4().hex[:8]}__"
        if self.tipo == "powershell":
            g = self.carpeta / f"orden{self.n}.ps1"
            # código: el del último .exe, o 1 si el ÚLTIMO comando del bloque falló ($? justo tras él, como una
            # terminal; contar $Error daría falsos fallos con guiones que manejan sus propios errores, p. ej. Activate.ps1)
            g.write_text(cmd + "\n$global:__duende_ok = $?\n", encoding="utf-8-sig")
            linea = (f"$global:__duende_ok = $true; $global:LASTEXITCODE = 0; . '{g}' 2>&1 | Out-String -Stream -Width 4096; "
                     f"$__c = if ($LASTEXITCODE) {{ $LASTEXITCODE }} elseif (-not $global:__duende_ok) {{ 1 }} else {{ 0 }}; "
                     f"Write-Output \"{marca} $__c\"\n")
        elif self.tipo == "bash":
            g = self.carpeta / f"orden{self.n}.sh"
            g.write_text(cmd.replace("\r\n", "\n") + "\n", encoding="utf-8")
            ruta = str(g).replace("\\", "/")
            linea = f"source '{ruta}' 2>&1; echo \"{marca} $?\"\n"
        elif self.tipo == "cmd":
            g = self.carpeta / f"orden{self.n}.bat"
            g.write_text("@echo off\r\n" + cmd.replace("\r\n", "\n").replace("\n", "\r\n") + "\r\n", encoding="utf-8")
            linea = f"call \"{g}\" 2>&1 & echo {marca} !errorlevel!\r\n"
        else:
            return cmd + "\n", ""
        return linea, marca

    # ------------------------------------------------------------- avisos
    def _avisar(self, evento: str, salida: str, codigo=None, cmd: str = ""):
        if self.vigilante is None:
            return
        self.vigilante.empujar({"tipo": "shell", "evento": evento, "id": self.sid, "cmd": cmd or self.nombre,
                                "codigo": codigo, "salida": recortar(salida, 8000),
                                "segundos": time.time() - (self.pendiente or {}).get("inicio", self.inicio)})

    def _monitor(self):
        """Avisa a Duende cuando termina una orden que seguía en marcha, cuando sale algo (listen) o al cerrarse."""
        while True:
            time.sleep(0.3)
            with self.cerrojo:
                if self.ocupada:
                    continue
                pendiente = self.pendiente
                if pendiente:
                    m = re.search(re.escape(pendiente["marca"]) + r" ?(-?\d+)?", self.mirar())
                    if m:
                        salida = _limpiar(self.nuevo(), self.tipo)
                        self._avisar("fin", salida, int(m.group(1) or 0), pendiente["cmd"])
                        self.pendiente = None
                        continue
                if (self.escuchar and not pendiente and self.mirar().strip()
                        and time.time() - self.ultimo_dato >= ESCUCHA_QUIETA):
                    self._avisar("salida", _limpiar(self.nuevo(), self.tipo))
                    continue
            if (not self.visible and not self.pendiente and not self.escuchar and self.viva()
                    and time.time() - self.ultimo_uso > INACTIVA):
                self.motivo_cierre = f"se cerró sola tras {INACTIVA // 60} min sin usarse"
                self.cerrar()
            if not self.viva():
                time.sleep(0.4)   # que llegue lo último del log
                with self.cerrojo:
                    if not self.aviso_cierre and (self.visible or self.escuchar or self.pendiente):
                        self.aviso_cierre = True
                        self._avisar("cerrada", _limpiar(self.nuevo(), self.tipo))
                return

    def cerrar(self):
        self.aviso_cierre = True   # la cierra Duende: no hace falta avisarle
        ABIERTAS.discard(self)
        try:
            if self.viva():
                from .terminal import matar_arbol
                matar_arbol(self.proc.pid)
        finally:
            import shutil
            shutil.rmtree(self.carpeta, ignore_errors=True)


def _argv(tipo: str, programa: str) -> list[str]:
    if programa:
        import shlex
        return shlex.split(programa, posix=os.name != "nt")
    if tipo == "powershell":
        if os.name != "nt":
            return ["pwsh", "-NoLogo", "-NoProfile", "-Command", "-"]
        return ["powershell.exe", "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", "-"]
    if tipo == "bash":
        from .terminal import bash_exe
        exe = bash_exe() if os.name == "nt" else "bash"
        if not exe:
            raise RuntimeError("no hay bash en este equipo (instala Git for Windows o usa powershell)")
        return [exe, "--noprofile", "--norc"]
    if tipo == "cmd":
        return ["cmd.exe", "/Q", "/V:ON", "/K"]
    if tipo == "python":
        return [sys.executable, "-u", "-i", "-q"]
    raise RuntimeError(f"tipo de shell desconocido: {tipo}")


class Shell(Herramienta):
    nombre = "shell"
    descripcion = (
        "Persistent shells that stay open in the background between calls (keeps current folder, variables, "
        "activated venv, ssh session, REPL state). Use it for several commands in the SAME session, interactive "
        "programs (python/node REPL, ssh, a CLI that asks questions, a database console), or a terminal the USER "
        "can see and type in. For a single command use run_command; for a server or long job use "
        "run_command(background=true).\n"
        "action='start' (type: powershell|bash|cmd|python, or program: any command line like 'ssh user@host'; "
        "optional name). visible=true opens a REAL terminal window on the user's screen that you share: the user "
        "can type in it and you see everything (lines the user typed appear as '⟪usuario⟫ ...'). Use visible=true "
        "whenever the user wants to see a terminal, type in it, or asks you to 'open/launch a terminal'. "
        "listen=true: you get an automatic notice whenever new output appears (e.g. the user typed something).\n"
        "action='send' (id, input): runs input in that shell and returns the new output plus the exit code. It does "
        "NOT block: if the command takes long or waits for someone to type (Read-Host, input(), a password, y/n), "
        "it returns after a few seconds and you get an automatic notice when it finishes. Meanwhile keep talking "
        "with the user or end your turn saying you are listening; do NOT poll with read. raw=true writes the text "
        "as-is (answer a prompt yourself, type into a REPL/ssh).\n"
        "action='read' (id, optional timeout): new output since you last looked. action='list'.\n"
        "action='close' (id, or id='all'): CLOSE shells when they are no longer needed: as soon as the task that "
        "needed it is done, when the user says they are finished or asks to close it, or when the program inside "
        "already ended. Do NOT close a visible window the user may still be using, nor one you are listening to "
        "for the user, unless they say so (if unsure, ask). Hidden shells idle for 20 min close by themselves, and "
        "all of them close when Duende exits or a new conversation starts."
    )
    parametros = {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["start", "send", "read", "list", "close"]},
            "id": {"type": "string", "description": "Shell id like 's1' (send/read/close)."},
            "type": {"type": "string", "enum": list(TIPOS), "description": "For start. Default powershell on Windows."},
            "program": {"type": "string", "description": "For start: any interactive program instead of a shell."},
            "name": {"type": "string", "description": "For start: a label, e.g. 'venv proyecto'."},
            "cwd": {"type": "string", "description": "For start: folder to start in."},
            "visible": {"type": "boolean", "description": "For start: open a real terminal window the user sees and can type in."},
            "listen": {"type": "boolean", "description": "For start/send: notify you whenever new output appears."},
            "input": {"type": "string", "description": "For send: the command(s) or text to write."},
            "raw": {"type": "boolean", "description": "For send: write as-is, no end marker (answers, REPL, ssh)."},
            "timeout": {"type": "integer", "description": "Max seconds send waits before returning (default 60), or read waits for output."},
        },
        "required": ["action"],
    }

    def resumen(self, args):
        a = args.get("action", "")
        if a == "send":
            return f"{args.get('id', '')}: {str(args.get('input', ''))[:100]}"
        if a == "start":
            return (args.get("program") or args.get("type") or "powershell") + (" (ventana visible)" if args.get("visible") else "")
        return " ".join(str(x) for x in (a, args.get("id")) if x)

    def peligro(self, args, ctx):
        if args.get("action") == "send" and not args.get("raw"):
            from .terminal import Ejecutar
            return Ejecutar().peligro({"command": args.get("input", "")}, ctx)
        return None

    def ejecutar(self, args, ctx: Contexto) -> Resultado:
        shells: dict[str, Sesion] = ctx.datos.setdefault("shells", {})
        a = args.get("action")
        if a == "list":
            if not shells:
                return Resultado("No hay shells abiertas.")
            return Resultado("\n".join(
                f"{k}  {s.nombre} ({s.tipo}{', ventana visible' if s.visible else ''})  "
                f"{'abierta' if s.viva() else 'cerrada (' + (s.motivo_cierre or str(s.proc.returncode)) + ')'}"
                f"  sin usar {int(time.time() - s.ultimo_uso)} s"
                f"{'  ocupada: ' + s.pendiente['cmd'][:60] if s.pendiente else ''}  {int(time.time() - s.inicio)} s"
                for k, s in shells.items()))
        if a == "start":
            return self._abrir(args, ctx, shells)
        if a == "close" and str(args.get("id") or "").lower() in ("all", "todas", "*"):
            n = len([x for x in shells.values() if x.viva()])
            cerrar_todas(ctx)
            return Resultado(f"Cerradas todas las shells ({n} abiertas)." if n else "No había shells abiertas.")
        s = shells.get(str(args.get("id") or ""))
        if not s:
            if len(shells) == 1 and not args.get("id"):
                s = next(iter(shells.values()))
            else:
                return Resultado(f"Error: no hay shell '{args.get('id')}'. Abiertas: {', '.join(shells) or 'ninguna'} "
                                 "(ábrela con action='start').", error=True)
        if a == "close":
            viva = s.viva()
            s.cerrar()
            shells.pop(s.sid, None)
            if not viva:
                return Resultado(f"La shell {s.sid} ya estaba cerrada{': ' + s.motivo_cierre if s.motivo_cierre else ''}.")
            return Resultado(f"Shell {s.sid} cerrada" + (" (y su ventana)." if s.visible else "."))
        s.ultimo_uso = time.time()
        if args.get("listen") is not None:
            s.escuchar = bool(args.get("listen"))
        if a == "read":
            espera = max(0, min(int(args.get("timeout") or 0), 600))
            fin = time.time() + espera
            while time.time() < fin and not s.mirar() and s.viva() and not ctx.datos.get("cancelar"):
                time.sleep(0.2)
            with s.cerrojo:
                texto = s.nuevo()
                if s.pendiente and s.pendiente["marca"] in texto:
                    s.pendiente = None
            return self._con_estado(s, _limpiar(texto, s.tipo) or "(nada nuevo)")
        if a == "send":
            return self._mandar(s, args, ctx)
        return Resultado("Error: action debe ser start, send, read, list o close.", error=True)

    def _abrir(self, args, ctx, shells) -> Resultado:
        vivas = {k: s for k, s in shells.items() if s.viva()}
        if len(vivas) >= MAX_SHELLS:
            return Resultado(f"Error: ya hay {MAX_SHELLS} shells abiertas; cierra alguna (action='close').", error=True)
        programa = str(args.get("program") or "").strip()
        tipo = str(args.get("type") or ("powershell" if os.name == "nt" else "bash")).lower()
        if programa:
            base = os.path.basename(programa.split()[0]).lower().removesuffix(".exe")
            tipo = {"powershell": "powershell", "pwsh": "powershell", "bash": "bash", "cmd": "cmd"}.get(base, "programa")
            if tipo != "programa":
                programa = ""   # una shell conocida: con nuestras opciones, para poder poner la marca de fin
        cwd = ctx.ruta(args["cwd"]) if args.get("cwd") else ctx.cwd
        if not Path(cwd).is_dir():
            return Resultado(f"Error: no existe la carpeta {cwd}.", error=True)
        entorno = os.environ.copy()
        entorno.update({"PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1", "GIT_PAGER": "cat", "PAGER": "cat",
                        "TERM": "dumb", "NO_COLOR": "1"})
        entorno.update(ctx.datos.get("entorno_extra", {}))
        n = 1
        while f"s{n}" in shells:
            n += 1
        sid = f"s{n}"
        visible = bool(args.get("visible"))
        from .. import fondo
        try:
            s = Sesion(sid, tipo, _argv(tipo, programa), Path(cwd), entorno, str(args.get("name") or ""),
                       visible=visible, vigilante=fondo.vigilante(ctx))
        except (OSError, RuntimeError, ValueError) as e:
            return Resultado(f"Error al abrir la shell: {e}", error=True)
        s.escuchar = bool(args.get("listen"))
        shells[sid] = s
        if tipo == "powershell":
            # Read-Host propio: el de PowerShell, con la entrada redirigida, no saca la pregunta por la salida (ni en
            # la ventana ni en el log), así que nadie veía «Introduce tu nombre:» y Duende no sabía que esperaba
            s.escribir("$ProgressPreference='SilentlyContinue'; [Console]::OutputEncoding=[Text.Encoding]::UTF8; "
                       "$OutputEncoding=[Text.Encoding]::UTF8; "
                       "function global:Read-Host { param([Parameter(Position=0)]$Prompt, [switch]$AsSecureString) "
                       "if ($Prompt) { [Console]::Out.Write(\"${Prompt}: \"); [Console]::Out.Flush() }; "
                       "$l = [Console]::In.ReadLine(); "
                       "if ($AsSecureString) { ConvertTo-SecureString $l -AsPlainText -Force } else { $l } }\n")
        time.sleep(1.5 if visible or tipo == "programa" else 0.8)
        inicial = _limpiar(s.nuevo(), tipo)
        if not s.viva():
            shells.pop(sid, None)
            return Resultado(f"Error: la shell se cerró nada más abrirse (código {s.proc.returncode}).\n{inicial}", error=True)
        extra = f"\nSalida inicial:\n{recortar(inicial, 4000)}" if inicial and tipo == "programa" else ""
        donde = ("Se ha abierto una VENTANA de terminal en la pantalla del usuario: puede escribir en ella y tú ves lo "
                 "que pasa. " if visible else "")
        escucha = "Te avisaré automáticamente cuando salga algo nuevo. " if s.escuchar else ""
        return Resultado(f"Shell {sid} abierta ({programa or tipo}) en {cwd}. {donde}{escucha}Mándale órdenes con "
                         f"shell(action='send', id='{sid}', input=...); se queda abierta hasta que la cierres.{extra}")

    def _mandar(self, s: Sesion, args, ctx) -> Resultado:
        if not s.viva():
            motivo = s.motivo_cierre or ("el usuario cerró la ventana" if s.visible else f"código {s.proc.returncode}")
            return Resultado(f"Error: la shell {s.sid} ya se cerró ({motivo}). Abre otra si la necesitas.", error=True)
        texto = str(args.get("input") if args.get("input") is not None else "")
        crudo = bool(args.get("raw")) or s.tipo in ("python", "programa")
        if s.pendiente and not crudo:
            return Resultado(f"Error: la shell {s.sid} sigue con `{s.pendiente['cmd'][:120]}` (quizá esperando que alguien "
                             "escriba). Si quieres contestarle tú, usa raw=true; si no, espera el aviso automático o abre "
                             "otra shell.", error=True)
        espera = max(1, min(int(args.get("timeout") or 60), 600))
        with s.cerrojo:
            s.ocupada = True
        try:
            s.nuevo()   # lo pendiente de antes no se mezcla con la respuesta
            if crudo:
                linea, marca = (texto if texto.endswith("\n") else texto + "\n"), ""
                if s.tipo == "cmd":
                    linea = linea.replace("\n", "\r\n")
            else:
                linea, marca = s.orden(texto)
            try:
                s.escribir(linea, mostrar=texto if s.visible else "")
            except OSError as e:
                return Resultado(f"Error escribiendo en la shell: {e}", error=True)
            enviado = time.time()
            limite = enviado + espera
            codigo = None
            while time.time() < limite and not ctx.datos.get("cancelar"):
                time.sleep(0.15)
                if not s.viva():
                    break
                visto = s.mirar()
                quieta = time.time() - max(s.ultimo_dato, enviado)
                if marca:
                    m = re.search(re.escape(marca) + r" ?(-?\d+)?", visto)
                    if m:
                        codigo = int(m.group(1)) if m.group(1) else 0
                        break
                    # tarda o espera que alguien escriba: no bloquear, ya avisará el monitor
                    ultima = visto.replace("\r", "").rsplit("\n", 1)[-1]
                    if quieta >= ESPERA_QUIETA or (ultima.strip() and PREGUNTA_RE.search(ultima) and quieta >= ESPERA_PREGUNTA):
                        break
                elif quieta >= QUIETA and time.time() - enviado >= QUIETA:
                    break
            with s.cerrojo:
                salida = s.nuevo()
                if marca and codigo is None:
                    s.pendiente = {"marca": marca, "cmd": texto, "inicio": enviado}
                elif s.pendiente and s.pendiente["marca"] in salida:   # contestó (raw) y la orden de antes acabó
                    s.pendiente = None
        finally:
            with s.cerrojo:
                s.ocupada = False
        if marca:
            salida = re.sub(re.escape(marca) + r".*", "", salida)
        salida = _limpiar(salida, s.tipo)
        partes = [recortar(salida, 15000) if salida else "(sin salida)"]
        if marca and codigo is not None:
            partes.append(f"[código de salida {codigo}]")
        elif marca:
            partes.append(f"[La orden sigue en marcha (tarda, o está esperando que alguien escriba{' en la ventana' if s.visible else ''}). "
                          "NO esperes ni mires con read: te llegará un aviso automático cuando termine. Sigue con otra "
                          "cosa o termina tu respuesta diciendo al usuario que estás pendiente."
                          + (" Si quieres contestar tú, usa send con raw=true." if not s.visible else "") + "]")
        return self._con_estado(s, "\n".join(partes))

    def _con_estado(self, s: Sesion, texto: str) -> Resultado:
        if not s.viva():
            texto += f"\n[la shell {s.sid} se ha cerrado (código {s.proc.returncode})]"
        return Resultado(texto)


def cerrar_todas(ctx: Contexto) -> None:
    for s in list(ctx.datos.get("shells", {}).values()):
        s.cerrar()
    ctx.datos.pop("shells", None)


@atexit.register
def _al_salir() -> None:
    """Que no queden shells huérfanas (ni ventanas sin nadie escuchando) al salir de Duende, salga como salga."""
    for s in list(ABIERTAS):
        try:
            s.cerrar()
        except Exception:
            pass


HERRAMIENTAS = [Shell()]
