"""Entrada de Duende: modo interactivo, modo una-orden (-p) y comandos con barra."""
from __future__ import annotations

import argparse
import base64
import datetime as dt
import json
import os
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

from rich.text import Text

from . import __version__, config
from .agente import Agente, Oyente
from .llm import Cliente
from .permisos import Copias
from .tools import Contexto
from .pensar import modo as modo_pensar

AYUDA = """\
[farol]Comandos[/]
  /nuevo            empezar una conversación limpia
  /conversaciones   ver las últimas
  /seguir [N]       retomar una conversación (sin número: la última)
  /modo libre       no preguntar nunca antes de hacer cosas (/modo normal para volver)
  /pensar [modo]    auto (no piensa en saludos ni charla) | siempre | nunca
  /rapido           pensar o no pensar antes de responder (más rápido sin pensar)
  /aprende [nombre] guardar lo que acaba de hacer como habilidad para la próxima vez
  /habilidades      ver las habilidades que ha aprendido
  /deshacer         deshacer el último archivo que tocó Duende
  /compactar        resumir la conversación para liberar contexto
  /memoria          abrir lo que Duende recuerda de ti
  /imagen RUTA [texto]   enseñarle una imagen
  /cd RUTA          cambiar la carpeta de trabajo
  /copiar           copiar la última respuesta al portapapeles
  /bien  /mal [por qué]  marcar esta conversación como buen o mal ejemplo (sirve para reentrenar)
  /perfil NOMBRE    reiniciar el modelo con perfil auto | ahorro | minimo
  /info             modelo, velocidad, VRAM
  /salir            cerrar (también Ctrl+D)
[farol]Atajos[/]
  Esc               parar lo que está haciendo
  Alt+Enter         nueva línea sin enviar
  !comando          ejecutar en la terminal tú mismo (sin pasar por el modelo)
"""

COMANDOS = ["/conversaciones", "/seguir", "/bien", "/mal", "/nuevo", "/modo", "/pensar", "/rapido", "/aprende", "/habilidades", "/deshacer", "/compactar", "/memoria", "/imagen", "/cd", "/copiar",
            "/perfil", "/info", "/ayuda", "/salir"]


class Sesion:
    def __init__(self, agente: Agente):
        self.agente = agente
        nombre = dt.datetime.now().strftime("%Y-%m-%d_%H%M%S")
        self.ruta = config.SESIONES / f"{nombre}.json"

    def guardar(self):
        datos = {"version": __version__, "fecha": dt.datetime.now().isoformat(), "cwd": str(self.agente.ctx.cwd),
                 "mensajes": _sin_imagenes(self.agente.mensajes), "herramientas": self.agente.herramientas,
                 "eventos": self.agente.registro}
        try:
            self.ruta.write_text(json.dumps(datos, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        except OSError:
            pass


def _sin_imagenes(mensajes):
    salida = []
    for m in mensajes:
        if isinstance(m.get("content"), list):
            m = dict(m)
            m["content"] = [p if p.get("type") != "image_url" else {"type": "text", "text": "[imagen]"} for p in m["content"]]
        salida.append(m)
    return salida


class Escucha:
    """Hilo que lee el teclado mientras el agente trabaja (Windows).

    Esc lo para. Lo demás que escribas se va juntando (se ve abajo, en la línea de estado) y con Enter se le pasa
    como nota: la lee en el siguiente paso, sin pararlo. Lo que dejes a medias aparece escrito en la siguiente
    pregunta, así que no se pierde nada.
    """
    def __init__(self, ctx: Contexto, ui=None):
        self.ctx = ctx
        self.ui = ui
        self.activo = False
        self.pausa = False
        self.buffer = ""                 # lo que estás escribiendo ahora
        self.notas: list[dict] = []      # notas enviadas que aún no ha leído
        self.diferido = ""               # comandos (/algo) escritos mientras trabajaba: para cuando termine
        self.al_nota = None              # se llama con cada nota enviada (pinta y la apunta en la conversación)
        self._candado = threading.Lock()
        self._hilo: threading.Thread | None = None

    def __enter__(self):
        self.activo = True
        if os.name == "nt":
            self._hilo = threading.Thread(target=self._bucle, daemon=True)
            self._hilo.start()
        return self

    def __exit__(self, *a):
        self.activo = False
        if self._hilo is not None:
            self._hilo.join(timeout=0.5)   # que no se quede leyendo teclas cuando vuelve la pregunta normal
            self._hilo = None
        self._mostrar()

    # lo usa el agente entre paso y paso
    def sacar_notas(self, solo_mirar: bool = False) -> list[dict]:
        with self._candado:
            if solo_mirar:
                return list(self.notas)
            notas, self.notas = self.notas, []
            return notas

    def sobrante(self) -> str:
        """Lo escrito que no llegó a enviarse (y los comandos diferidos), para la siguiente pregunta."""
        with self._candado:
            partes = [x for x in (self.diferido, self.buffer.strip()) if x]
            self.diferido, self.buffer = "", ""
        self._mostrar()
        return " ".join(partes)

    def _mostrar(self):
        if self.ui is not None:
            self.ui.borrador_nota = self.buffer if self.activo else ""

    def _enviar(self):
        texto = self.buffer.strip()
        self.buffer = ""
        if not texto:
            return
        if texto.startswith("/"):   # los comandos son para Duende-programa, no para el modelo: cuando termine
            self.diferido = texto
            if self.ui is not None:
                self.ui.c.print(Text(f"  → {texto}: lo dejo escrito para cuando termine", style="tenue"))
            return
        nota = {"id": uuid.uuid4().hex[:8], "texto": texto}
        with self._candado:
            self.notas.append(nota)
        if self.al_nota:
            try:
                self.al_nota(nota)
            except Exception:
                pass

    def tecla(self, k: str, segunda=None):
        """Una tecla pulsada mientras trabaja. segunda: lee la segunda mitad de las teclas especiales."""
        if k == "\x1b":
            self.ctx.datos["cancelar"] = True
        elif k in ("\x00", "\xe0"):     # flechas, F1...: vienen en dos partes y no escriben nada
            if segunda:
                segunda()
        elif k in ("\r", "\n"):
            self._enviar()
        elif k == "\x08":               # retroceso
            self.buffer = self.buffer[:-1]
        elif k == "\x15":               # Ctrl+U: borrar la línea
            self.buffer = ""
        elif k == "\t":
            self.buffer += " "
        elif k >= " ":
            self.buffer += k
        self._mostrar()

    def _bucle(self):
        import msvcrt
        while self.activo:
            if not self.pausa and msvcrt.kbhit():
                k = msvcrt.getwch()
                if k == "\x1b":
                    # en algunos terminales las flechas llegan como Esc + «[A»: eso no es pararlo
                    time.sleep(0.02)
                    if msvcrt.kbhit():
                        siguiente = msvcrt.getwch()
                        if siguiente in ("[", "O"):
                            while msvcrt.kbhit():
                                c = msvcrt.getwch()
                                if c.isalpha() or c == "~":
                                    break
                            continue
                        self.tecla(k)          # Esc de verdad, y luego lo que venía detrás
                        self.tecla(siguiente)
                        continue
                # flechas y F1...: la segunda mitad siempre llega (la da la propia función), aunque kbhit aún no lo
                # diga: se lee siempre para que no se cuele una «H» o una «P» en lo que escribes
                self.tecla(k, msvcrt.getwch)
                continue
            time.sleep(0.03)


def leer_memoria() -> str:
    try:
        return config.MEMORIA.read_text(encoding="utf-8")
    except OSError:
        return ""


def imagen_url(ruta: Path) -> str:
    tipo = {".jpg": "jpeg", ".jpeg": "jpeg", ".webp": "webp", ".gif": "gif"}.get(ruta.suffix.lower(), "png")
    return f"data:image/{tipo};base64," + base64.b64encode(ruta.read_bytes()).decode()


def crear_contexto(cwd: Path, aj: config.Ajustes) -> Contexto:
    return Contexto(cwd=cwd, plataforma="windows" if config.ES_WINDOWS else "linux", modo=aj.modo,
                    copias=Copias(config.COPIAS / dt.datetime.now().strftime("%Y-%m-%d_%H%M%S")))


# ------------------------------------------------------------------ interactivo
def interactivo(aj: config.Ajustes, cwd: Path, servidor_ok_info: str, servidor, seguir: bool = False):
    from prompt_toolkit import PromptSession
    from prompt_toolkit.completion import WordCompleter
    from prompt_toolkit.formatted_text import HTML
    from prompt_toolkit.history import FileHistory
    from prompt_toolkit.key_binding import KeyBindings
    from prompt_toolkit.styles import Style

    from .ui import UI

    ui = UI()
    ui.portada(__version__, servidor_ok_info)
    cliente = config.crear_cliente(aj)
    ctx = crear_contexto(cwd, aj)
    ctx.confirmar = None
    escucha = Escucha(ctx, ui)

    def confirmar(t, d):
        escucha.pausa = True
        try:
            ok = ui.confirmar(t, d)
            if getattr(ui, "modo_libre_pedido", False):
                ctx.modo = "libre"
                ui.modo_libre_pedido = False
            return ok
        finally:
            escucha.pausa = False

    def preguntar(q, ops):
        escucha.pausa = True
        try:
            return ui.preguntar(q, ops)
        finally:
            escucha.pausa = False

    ctx.confirmar, ctx.preguntar = confirmar, preguntar
    agente = Agente(cliente, aj, ctx, ui, memoria=leer_memoria())
    sesion = Sesion(agente)
    from . import compartidas
    grabadora = compartidas.Grabadora(ui, compartidas.nueva(ctx.cwd))
    agente.oyente = grabadora
    # escribirle mientras trabaja: Enter manda una nota que lee en el siguiente paso
    agente.leer_notas = escucha.sacar_notas

    def al_nota(nota: dict):
        ui.nota_enviada(nota["texto"])
        try:   # para que también se vea en la app si abres esta conversación allí
            grabadora.sesion.cerrar_trozo()
            grabadora.sesion.emitir("nota", id=nota["id"], texto=nota["texto"])
        except Exception:
            pass

    escucha.al_nota = al_nota

    def retomar(sm):
        """Carga una conversación guardada para seguirla aquí."""
        guardados = getattr(sm, "_mensajes_guardados", []) or []
        agente.reiniciar(leer_memoria())
        agente.mensajes = [agente.mensajes[0]] + guardados[1:]
        sm.agente = agente
        grabadora.cambiar(sm)
        ui.c.print(f"  retomo «{sm.titulo or 'sin título'}» ({compartidas.hace(sm.actualizada)})", style="farol2")
        # recordatorio de lo último que se habló
        ultimos = [e for e in sm.eventos if e.get("tipo") in ("usuario", "fin")][-6:]
        for e in ultimos:
            if e["tipo"] == "usuario":
                ui.c.print(f"  ✦ {e.get('texto', '')[:200]}", style="tenue", markup=False)
            elif e.get("final"):
                ui.c.print(f"    {e['final'][:300]}", style="tenue", markup=False)

    if seguir:
        previas = compartidas.listar(1)
        if previas:
            retomar(previas[0])
    teclas = KeyBindings()

    @teclas.add("escape", "enter")
    def _(e):
        e.current_buffer.insert_text("\n")

    def barra():
        pct = 100 * agente.tokens_usados / aj.contexto
        return HTML(f" <b>✦ duende</b>  {ctx.cwd}   contexto {pct:.0f}%   {ctx.modo}" + ("   rápido" if not aj.pensar else ""))

    entrada = PromptSession(history=FileHistory(str(config.HISTORIAL)), key_bindings=teclas,
                            completer=WordCompleter(COMANDOS, sentence=True), complete_while_typing=True,
                            bottom_toolbar=barra, multiline=False,
                            style=Style.from_dict({"bottom-toolbar": "noreverse bg:#1f1c19 #b3aa9d",
                                                   "completion-menu": "bg:#1f1c19 #ffbf66",
                                                   "completion-menu.completion.current": "bg:#3a2b18 #f5a742"}))
    ultima = ""
    siguiente = None   # notas que llegaron justo cuando acababa: se atienden sin volver a preguntar
    prefijo = ""       # lo que escribiste mientras trabajaba y no llegaste a enviar: sale ya escrito
    while True:
        desde_notas = False
        if siguiente:
            texto, siguiente, desde_notas = siguiente, None, True
            ui.c.print(Text("  → sigo con lo que me has escrito", style="farol2"))
        else:
            try:
                texto = entrada.prompt(HTML("<style fg='#f5a742'><b>✦ </b></style>"), default=prefijo).strip()
            except KeyboardInterrupt:
                prefijo = ""
                continue
            except EOFError:
                break
            prefijo = ""
        if not texto:
            continue
        imagenes = None
        if texto.startswith("!"):
            p = subprocess.run(["powershell", "-NoProfile", "-Command", texto[1:]] if os.name == "nt" else ["bash", "-c", texto[1:]],
                               cwd=str(ctx.cwd), capture_output=True, text=True, encoding="utf-8", errors="replace")
            ui.c.print((p.stdout + p.stderr).rstrip() or "(sin salida)", style="tenue", markup=False)
            agente.mensajes.append({"role": "user", "content": f"[El usuario ejecutó en la terminal: {texto[1:]}]\n{(p.stdout + p.stderr)[-4000:]}"})
            agente.mensajes.append({"role": "assistant", "content": "Visto."})
            continue
        if texto.startswith("/"):
            cmd, _, resto = texto.partition(" ")
            resto = resto.strip()
            if cmd in ("/salir", "/exit", "/quit"):
                break
            if cmd == "/ayuda" or cmd == "/help":
                ui.c.print(AYUDA)
            elif cmd == "/nuevo":
                agente.reiniciar(leer_memoria())
                sesion = Sesion(agente)
                grabadora.cambiar(compartidas.nueva(ctx.cwd))
                ui.c.print("  conversación nueva", style="tenue")
            elif cmd == "/conversaciones":
                lista = compartidas.listar(15)
                if not lista:
                    ui.c.print("  aún no hay conversaciones guardadas", style="tenue")
                for i, sm in enumerate(lista, 1):
                    ocupada = "  (abierta en otra terminal)" if sm.bloqueada_por() == "pc" and sm.id != grabadora.sesion.id else ""
                    actual = "  ← esta" if sm.id == grabadora.sesion.id else ""
                    ui.c.print(f"  {i:>2}. {(sm.titulo or 'sin título')[:60]}  ·  {compartidas.hace(sm.actualizada)}{ocupada}{actual}", markup=False)
                if lista:
                    ui.c.print("  /seguir N para retomar una", style="tenue")
            elif cmd == "/seguir":
                lista = compartidas.listar(15)
                try:
                    elegida = lista[int(resto) - 1] if resto else (lista[0] if lista else None)
                except (ValueError, IndexError):
                    elegida = next((x for x in lista if x.id.startswith(resto)), None)
                if elegida is None:
                    ui.c.print("  no la encuentro; mira /conversaciones", style="mal")
                else:
                    retomar(elegida)
            elif cmd == "/modo":
                ctx.modo = "libre" if (resto or ("libre" if ctx.modo == "normal" else "normal")) == "libre" else "normal"
                ui.c.print(f"  modo {ctx.modo}" + ("  (no preguntaré nada)" if ctx.modo == "libre" else "  (preguntaré antes de lo peligroso)"), style="farol2")
            elif cmd == "/pensar":
                elegido = (resto or "").strip().lower()
                if elegido not in ("auto", "siempre", "nunca"):
                    elegido = {"auto": "siempre", "siempre": "nunca", "nunca": "auto"}[modo_pensar(aj.pensar, aj.pensar_auto)]
                aj.pensar, aj.pensar_auto = elegido != "nunca", elegido == "auto"
                ui.c.print("  pensar: " + {"auto": "auto (no piensa en saludos ni charla corta)", "siempre": "siempre",
                                            "nunca": "nunca (modo rápido)"}[elegido], style="farol2")
            elif cmd == "/rapido":
                aj.pensar = not aj.pensar
                ui.c.print("  " + ("pensando antes de responder" if aj.pensar else "modo rápido: sin pensar"), style="farol2")
            elif cmd == "/aprende":
                from .habilidades import peticion_aprender
                texto = peticion_aprender(resto)
                ctx.datos["aprender_autorizado"] = True
            elif cmd == "/habilidades":
                from .habilidades import listar as listar_habilidades
                lista = listar_habilidades()
                if not lista:
                    ui.c.print("  Aún no ha aprendido ninguna. Tras una tarea, escribe /aprende para que la guarde.", style="tenue")
                for h in lista:
                    ui.c.print(f"  [farol]{h['nombre']}[/]  {h['descripcion']}  [tenue]· usada {h['usos']} veces[/]")
                ui.c.print(f"  [tenue]Están en {config.HOME / 'habilidades'} (puedes editarlas a mano)[/]")
            elif cmd == "/deshacer":
                ui.c.print("  " + ctx.copias.deshacer(), style="farol2")
            elif cmd == "/compactar":
                agente.compactar()
                ui.c.print(f"  contexto: {agente.tokens_usados} tokens", style="tenue")
            elif cmd == "/memoria":
                config.asegurar_carpetas()
                os.startfile(config.MEMORIA) if os.name == "nt" else ui.c.print(leer_memoria())
            elif cmd == "/cd":
                destino = ctx.ruta(resto or str(Path.home()))
                if destino.is_dir():
                    ctx.cwd = destino
                    agente.mensajes.append({"role": "user", "content": f"[La carpeta de trabajo ahora es {destino}]"})
                    agente.mensajes.append({"role": "assistant", "content": "Vale."})
                    ui.c.print(f"  {destino}", style="tenue")
                else:
                    ui.c.print(f"  no existe {destino}", style="mal")
            elif cmd in ("/bien", "/mal"):
                carpeta = config.HOME / ("ejemplos_buenos" if cmd == "/bien" else "ejemplos_malos")
                carpeta.mkdir(parents=True, exist_ok=True)
                destino = carpeta / (dt.datetime.now().strftime("%Y-%m-%d_%H%M%S") + ".json")
                destino.write_text(json.dumps({"comentario": resto, "mensajes": _sin_imagenes(agente.mensajes),
                                               "herramientas": agente.herramientas}, ensure_ascii=False, indent=1, default=str),
                                   encoding="utf-8")
                ui.c.print(f"  apuntado como {'buen' if cmd == '/bien' else 'mal'} ejemplo ({destino.name})", style="farol2")
            elif cmd == "/copiar":
                try:
                    import pyperclip
                    pyperclip.copy(ultima)
                    ui.c.print("  copiado", style="tenue")
                except Exception as e:
                    ui.c.print(f"  {e}", style="mal")
            elif cmd == "/imagen":
                partes = resto.split(" ", 1)
                ruta = ctx.ruta(partes[0]) if partes and partes[0] else None
                if not ruta or not ruta.exists():
                    ui.c.print("  uso: /imagen RUTA texto", style="mal")
                    continue
                imagenes = [imagen_url(ruta)]
                texto = partes[1] if len(partes) > 1 else "Mira esta imagen."
            elif cmd == "/perfil":
                if servidor is None:
                    ui.c.print("  el servidor no lo arrancó Duende", style="mal")
                    continue
                servidor.parar()
                time.sleep(1.5)
                ok = servidor.arrancar(resto or None, esperar=None)
                ui.c.print(f"  perfil {servidor.perfil.nombre if servidor.perfil else '?'}: {'listo' if ok else 'falló'}", style="farol2")
            elif cmd == "/info":
                from .servidor import vram_usada_mb
                perf = servidor.perfil.nombre if servidor and servidor.perfil else "externo"
                ui.c.print(f"  modelo {aj.gguf}\n  perfil {perf} · VRAM ahora {vram_usada_mb()} MB · pico {servidor.pico_mb if servidor else '?'} MB"
                           f"\n  última velocidad {agente.ultima_velocidad:.1f} tok/s · contexto {agente.tokens_usados}/{aj.contexto}", style="tenue")
            else:
                ui.c.print(f"  no conozco {cmd}. /ayuda", style="mal")
            if cmd not in ("/imagen", "/aprende"):
                continue
        if servidor is not None and not servidor.vivo():
            ui.aviso("El modelo no está en marcha; lo arranco…")
            if not servidor.arrancar():
                continue
        sm = grabadora.sesion
        ui.c.print()
        ui.cwd = ctx.cwd
        sm.agente = agente
        sm.bloquear("pc")
        if not sm.titulo:
            sm.titulo = texto.strip().splitlines()[0][:60]
        if not desde_notas:   # las notas ya se apuntaron al escribirlas
            sm.emitir("usuario", texto=texto, imagenes=[], archivos=[])
        final_turno = ""
        try:
            with escucha:
                final_turno = agente.turno(texto, imagenes)
                ultima = final_turno or ultima
        except KeyboardInterrupt:
            ui._parar_live()
            reparar_historial(agente)
            ui.aviso("Parado.")
        finally:
            ctx.datos["aprender_autorizado"] = False
            reparar_historial(agente)
            sm.cerrar_trozo()
            sm.emitir("fin", final=final_turno or "", tokens=agente.tokens_usados, contexto=aj.contexto,
                      velocidad=round(agente.ultima_velocidad, 1))
            try:
                sm.guardar()
            except Exception:
                pass
            sm.desbloquear()
        # notas que no llegó a leer
        pendientes = escucha.sacar_notas()
        if pendientes:
            ids = [n["id"] for n in pendientes]
            if ctx.datos.get("cancelar"):
                # lo has parado: vuelven escritas a la pregunta, por si quieres mandarlas
                grabadora.sesion.emitir("nota_leida", ids=ids, descartadas=True)
                prefijo = " ".join(n["texto"] for n in pendientes)
            else:   # llegaron justo al acabar: las atiende ahora mismo
                grabadora.notas_leidas(ids)
                siguiente = "\n".join(n["texto"] for n in pendientes)
        resto = escucha.sobrante()
        if resto:
            prefijo = (prefijo + " " + resto).strip()
        ui.estado(agente.tokens_usados, aj.contexto, agente.ultima_velocidad, ctx.modo, aj.pensar)
        ui.c.print()
        sesion.guardar()
    sesion.guardar()
    from .tools import navegador
    navegador.cerrar(ctx)
    from .tools.shells import cerrar_todas
    cerrar_todas(ctx)


def reparar_historial(agente: Agente):
    """Si se cortó a mitad, cada llamada a herramienta necesita su respuesta."""
    pendientes = {}
    for m in agente.mensajes:
        if m["role"] == "assistant":
            for t in m.get("tool_calls") or []:
                pendientes[t["id"]] = True
        elif m["role"] == "tool":
            pendientes.pop(m.get("tool_call_id"), None)
    for i in pendientes:
        agente.mensajes.append({"role": "tool", "tool_call_id": i, "content": "Cancelado por el usuario."})


# ------------------------------------------------------------- una orden (-p)
class OyenteTexto(Oyente):
    def __init__(self, json_mode: bool):
        self.json_mode = json_mode

    def herramienta_inicio(self, nombre, args, resumen):
        # también con --json (va a stderr): las baterías la guardan y, si una tarea se corta por tiempo, se ve en qué
        print(f"· {time.strftime('%H:%M:%S')} {nombre} {resumen[:120]}", file=sys.stderr, flush=True)

    def aviso(self, texto):
        print(f"! {texto}", file=sys.stderr, flush=True)


def una_orden(aj: config.Ajustes, cwd: Path, texto: str, json_mode: bool, salida: str | None):
    cliente = config.crear_cliente(aj)
    ctx = crear_contexto(cwd, aj)
    ctx.modo = "libre"
    agente = Agente(cliente, aj, ctx, OyenteTexto(json_mode), memoria=leer_memoria())
    final = agente.turno(texto)
    reparar_historial(agente)
    if salida:
        Path(salida).write_text(json.dumps({"mensajes": _sin_imagenes(agente.mensajes), "final": final},
                                           ensure_ascii=False, indent=1), encoding="utf-8")
    if json_mode:
        print(json.dumps({"final": final, "pasos": len(agente.registro), "tokens": agente.tokens_usados}, ensure_ascii=False))
    else:
        print(final)


def elegir_modelo(aj) -> str | None:
    """Menú con flechas: ¿qué duende despierto? Devuelve la ruta del GGUF (None si cancelas con Ctrl+C)."""
    from prompt_toolkit.shortcuts import choice
    from prompt_toolkit.styles import Style
    opciones = config.modelos_elegibles()
    ultimo = aj.extra.get("modelo_elegido") or config.nombre_modelo(aj.gguf)
    if not any(n == ultimo for n, _, _ in opciones):
        ultimo = opciones[0][0]
    estilo = Style.from_dict({"selected-option": "#f5a742 bold", "number": "#6e7681", "frame.border": "#f5a742"})
    try:
        nombre = choice(
            [("#f5a742", "✦ "), ("bold", "¿Qué duende despierto?"), ("#6e7681", "   (flechas y Enter · luego cambias con /modelo)")],
            options=[(n, [("bold", f"{n:<11}"), ("#9aa0a6", d)]) for n, d, _ in opciones],
            default=ultimo, style=estilo, symbol="›")
    except (KeyboardInterrupt, EOFError):
        return None
    config.guardar_extra("modelo_elegido", nombre)
    return next(r for n, _, r in opciones if n == nombre)


def main(argv=None):
    if os.name == "nt":
        try:
            sys.stdout.reconfigure(encoding="utf-8")
            sys.stderr.reconfigure(encoding="utf-8")
        except Exception:
            pass
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] in (["instalar"], ["install"]):
        from . import instalar
        sys.exit(instalar.main(argv[1:]))
    if argv[:1] in (["equipo"], ["hardware"]):
        from . import instalar
        sys.exit(instalar.main(argv[1:], solo_mirar=True))
    ap = argparse.ArgumentParser(prog="duende", description="Agente local: hace cosas en tu PC con un modelo que "
                                 "corre en tu PC. Primera vez: duende instalar")
    ap.add_argument("orden", nargs="*", help="Si das una orden, la hace y termina.")
    ap.add_argument("-p", "--print", dest="imprimir", action="store_true", help="Modo una orden sin pantalla.")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--guardar", help="Guardar la conversación en este JSON.")
    ap.add_argument("--cd", help="Carpeta de trabajo.")
    ap.add_argument("--url", help="URL del servidor (no arranca uno propio).")
    ap.add_argument("--gguf", help="Usar este modelo GGUF en vez del de los ajustes.")
    ap.add_argument("--perfil", help="auto | ahorro | minimo")
    ap.add_argument("--libre", action="store_true", help="No preguntar nunca.")
    ap.add_argument("--seguir", action="store_true", help="Retomar la última conversación.")
    ap.add_argument("--rapido", action="store_true", help="Sin pensar.")
    ap.add_argument("--clasico", action="store_true", help="La pantalla de antes (sin la caja de escribir fija).")
    ap.add_argument("--nvidia", action="store_true", help="Modelos gratis de NVIDIA en la nube (clave en NVIDIA_API_KEY).")
    ap.add_argument("--modelo", help="Con --nvidia: el modelo, sin menú (p. ej. moonshotai/kimi-k3.1-pro).")
    ap.add_argument("--local", action="store_true", help="Usar el modelo de este PC aunque los ajustes digan nube.")
    a = ap.parse_args(argv)

    config.asegurar_carpetas()
    aj = config.Ajustes.cargar()
    if a.url:
        aj.url, aj.arrancar_servidor = a.url, False
    if a.local:
        aj.proveedor = ""
    elif a.nvidia:
        aj.proveedor = "nvidia"
    if aj.proveedor and not a.url:
        from . import proveedores
        p = proveedores.PROVEEDORES[aj.proveedor]
        if not proveedores.clave(p):
            print(proveedores.explicar_clave(p), file=sys.stderr)
            sys.exit(1)
        modelo = a.modelo or (aj.extra.get("modelo_nube") if not a.nvidia else "")
        if not modelo:
            try:
                modelo = proveedores.elegir(p, aj.extra.get("modelo_nube", ""))
            except Exception as e:
                print(f"No he podido pedir la lista de modelos a {p.nombre}: {e}", file=sys.stderr)
                sys.exit(1)
            if not modelo:
                return
        config.guardar_extra("modelo_nube", modelo)
        aj.url, aj.modelo, aj.gguf = p.url, modelo, modelo
        aj.arrancar_servidor, aj.contexto, aj.vram_limite_mb = False, p.contexto, 0
    if a.gguf:
        aj.gguf = a.gguf
    if a.libre:
        aj.modo = "libre"
    if a.rapido:
        aj.pensar = False
    cwd = Path(a.cd).resolve() if a.cd else Path.cwd()

    servidor = None
    info = aj.url
    cliente = config.crear_cliente(aj)
    # `duende` a secas: elegir qué duende despertar (si no hay ya uno en marcha que usar)
    if (not a.gguf and not a.orden and not a.imprimir and aj.arrancar_servidor and sys.stdin.isatty()
            and len(config.modelos_elegibles()) > 1 and not cliente.disponible()):
        elegido = elegir_modelo(aj)
        if elegido is None:
            return
        aj.gguf = elegido
    if not cliente.disponible() and aj.arrancar_servidor and not (aj.gguf and aj.llama_server):
        print("✦ Aún no hay modelo. Escribe primero:  duende instalar\n"
              "  (mira tu ordenador y baja lo que le va; o usa --url si ya tienes un servidor compatible con OpenAI)",
              file=sys.stderr)
        sys.exit(1)
    if not cliente.disponible() and aj.arrancar_servidor:
        from .servidor import Servidor
        avisos = []
        servidor = Servidor(aj, al_aviso=lambda t: print(f"\n! {t}", file=sys.stderr, flush=True))
        print("✦ despertando al duende (cargando el modelo, tarda ~30-60 s)…", file=sys.stderr, flush=True)
        if not servidor.arrancar(a.perfil):
            sys.exit(1)
        aj.contexto = servidor.contexto
        info = f"duende {config.nombre_modelo(aj.gguf)} · modo {servidor.perfil.nombre} · contexto {aj.contexto // 1024}k"
    elif aj.proveedor:
        info = f"{aj.modelo} · en la nube ({aj.proveedor}) · contexto {aj.contexto // 1024}k"
    elif cliente.disponible():
        cargado = cliente.modelo_cargado()
        if cargado:
            aj.gguf = cargado
        quien = f"duende {config.nombre_modelo(cargado)} " if cargado else "modelo "
        info = f"{quien}en {aj.url} (ya estaba en marcha) · contexto {aj.contexto // 1024}k"

    try:
        if a.orden or a.imprimir:
            texto = " ".join(a.orden) if a.orden else sys.stdin.read()
            una_orden(aj, cwd, texto, a.json, a.guardar)
        else:
            if a.clasico or not sys.stdin.isatty():
                interactivo(aj, cwd, info, servidor, seguir=a.seguir)
            else:   # la caja de escribir siempre abajo
                from .tui import ejecutar as pantalla_nueva
                pantalla_nueva(aj, cwd, info, servidor, seguir=a.seguir)
    finally:
        if servidor is not None:
            servidor.parar()
