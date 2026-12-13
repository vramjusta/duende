"""Terminal de Duende al estilo de Claude Code.

- La caja de escribir está siempre abajo, con borde redondeado. Mientras trabaja sigue ahí: lo que escribas se le
  pasa como nota en el siguiente paso, sin pararlo.
- Encima va la conversación: tus mensajes con «>», lo que dice y hace el duende con «●» y lo que devuelve cada
  herramienta con «╰». Los diffs salen con números de línea y fondo verde/rojo.
- Los permisos y las preguntas salen como un menú que se elige con las flechas (o con 1, 2, 3).
- Debajo de la caja, una línea con los atajos y el estado (modo, pensar, contexto, velocidad).

Hecho con prompt_toolkit (caja, estado, atajos) y rich (texto con formato, que se imprime encima de la caja gracias
a patch_stdout). La pantalla de antes sigue en `duende --clasico`.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import random
import re
import subprocess
import sys
import textwrap
import threading
import time
import uuid
from io import StringIO
from pathlib import Path

from prompt_toolkit.application import Application
from prompt_toolkit.completion import Completer, Completion, ThreadedCompleter
from prompt_toolkit.filters import Condition, has_focus
from prompt_toolkit.formatted_text import ANSI, to_formatted_text
from prompt_toolkit.history import FileHistory
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.keys import Keys
from prompt_toolkit.layout import ConditionalContainer, HSplit, Layout, VerticalAlign, VSplit, Window, WindowAlign
from prompt_toolkit.layout.controls import FormattedTextControl
from prompt_toolkit.layout.dimension import Dimension as D
from prompt_toolkit.layout.menus import CompletionsMenu
from prompt_toolkit.layout.processors import Processor, Transformation
from prompt_toolkit.layout.utils import explode_text_fragments
from prompt_toolkit.output.color_depth import ColorDepth
from prompt_toolkit.patch_stdout import patch_stdout
from prompt_toolkit.styles import Style
from prompt_toolkit.widgets import TextArea
from rich import box
from rich.console import Console, Group
from rich.markdown import Heading, Markdown
from rich.panel import Panel
from rich.text import Text

from . import __version__, config, fondo, formulas, imagenes_terminal
from .agente import Agente, Oyente
from .llm import Cliente, Respuesta
from .pensar import modo as modo_pensar
from .tools.base import Resultado
from rich.theme import Theme

from .ui import FAROL, VERBOS, resumen_resultado
from .ui import TEMA as _TEMA_BASE

TEMA = Theme({**_TEMA_BASE.styles, "markdown.code": "#ffbf66", "markdown.code_block": "#d8d0c4",
              "markdown.link": "#ffbf66 underline", "markdown.block_quote": "#b3aa9d", "markdown.item.bullet": "#f5a742",
              "markdown.item.number": "#f5a742", "markdown.hr": "#4a443d", "markdown.table.border": "#4a443d"})

# ------------------------------------------------------------------ aspecto
VIVA_MAX = 14   # líneas de la respuesta (o del pensamiento) que se ven mientras las escribe
ESTILO = Style.from_dict({
    "caja": "#4a443d",
    "caja.viva": "#8a6a3a",
    "prompt": "#f5a742 bold",
    "entrada": "#eee8de",
    "placeholder": "#6f675d italic",
    "imagen": "#f5a742 bold",
    "pie": "#7f776c",
    "pie.libre": "#ec8471",
    "pie.aviso": "#f5a742",
    "fondo.titulo": "#8fae7a",
    "fondo.id": "#7f776c",
    "fondo.cmd": "#d8d0c4",
    "viva.farol": "#f5a742 bold",
    "viva.verbo": "#ffbf66",
    "viva.tenue": "#7f776c",
    "viva.piensa": "#8f877b italic",
    "viva.texto": "#d8d0c4",
    "viva.punto": "#f5a742",
    "viva.herr": "#eee8de bold",
    "pregunta.borde": "#f5a742",
    "pregunta.titulo": "#eee8de bold",
    "pregunta.texto": "#b3aa9d",
    "pregunta.detalle": "#eee8de",
    "pregunta.op": "#b3aa9d",
    "pregunta.sel": "#f5a742 bold",
    "pregunta.tenue": "#7f776c",
    "completion-menu": "bg:#1f1c19 #b3aa9d",
    "completion-menu.completion": "bg:#1f1c19 #d8d0c4",
    "completion-menu.completion.current": "bg:#3a2b18 #f5a742 bold",
    "completion-menu.meta.completion": "bg:#1f1c19 #7f776c",
    "completion-menu.meta.completion.current": "bg:#3a2b18 #ffbf66",
})

NOMBRES = {
    "read_file": "Leer", "write_file": "Escribir", "edit_file": "Editar", "list_dir": "Carpeta",
    "find_files": "Buscar archivos", "grep": "Buscar texto", "run_command": "Terminal", "process": "Proceso",
    "web_search": "Buscar en internet", "web_fetch": "Leer web", "show_image": "Imagen", "screenshot": "Captura",
    "computer": "Ratón y teclado", "windows": "Ventanas", "clipboard": "Portapapeles", "browser": "Navegador",
    "todo": "Tareas", "ask_user": "Pregunta", "memory": "Memoria", "schedule": "Programar", "skill": "Habilidad",
    "recall": "Recordar",
}

COMANDOS = [
    ("/ayuda", "comandos y atajos"), ("/nuevo", "conversación nueva"),
    ("/conversaciones", "las últimas"), ("/seguir", "retomar una conversación  [N]"),
    ("/aprende", "guardar lo que acaba de hacer como habilidad  [nombre]"), ("/habilidades", "lo que ha aprendido · importar RUTA: instala un SKILL.md"),
    ("/pensar", "auto · siempre · nunca"), ("/modo", "normal (pide permiso) · libre"),
    ("/rapido", "pensar o no pensar"), ("/deshacer", "deshacer el último archivo que tocó"),
    ("/compactar", "resumir la conversación para liberar memoria"), ("/memoria", "abrir lo que recuerda de ti"),
    ("/imagen", "enseñarle una imagen  RUTA [texto]"), ("/cd", "cambiar la carpeta de trabajo  RUTA"),
    ("/copiar", "copiar la última respuesta"), ("/bien", "marcar esta conversación como buen ejemplo"),
    ("/mal", "marcar como mal ejemplo  [por qué]"), ("/perfil", "reiniciar el modelo  auto · ahorro · minimo"),
    ("/pensamiento", "ver u ocultar todo lo que piensa (también /thinking o Ctrl+O)"),
    ("/modelo", "cambiar de modelo sin perder la conversación (los que tengas bajados)"),
    ("/fondo", "lo que corre en segundo plano · parar ID"),
    ("/info", "modelo, velocidad y memoria de la gráfica"), ("/salir", "cerrar"),
]

AYUDA = """[farol]Atajos[/]
  [farol2]Enter[/]            enviar · mientras trabaja: se lo pasa como nota, sin pararlo
  [farol2]Ctrl+Enter[/] · [farol2]Shift+Enter[/]  nueva línea (también Ctrl+J, «\\» + Enter o Alt+Enter)
  [farol2]Esc[/]              parar lo que está haciendo · dos veces: borrar lo escrito
  [farol2]Shift+Tab[/]        cambiar entre «con permiso» y «libre» (no pregunta nada)
  [farol2]Ctrl+C[/]           borrar lo escrito · dos veces seguidas: salir
  [farol2]↑ ↓[/]              mensajes anteriores
  [farol2]Alt+V[/] · [farol2]Ctrl+V[/]    pegar una imagen (una captura de Win+Shift+S, o un archivo de imagen copiado)
  [farol2]/[/] comandos · [farol2]@[/] archivos de la carpeta · [farol2]!orden[/] la ejecutas tú en la terminal
[farol]Comandos[/]"""

AVISO_FIN_SEGUNDOS = 20   # si tarda más y no estás mirando la terminal, notificación de Windows al acabar


def _ventana_terminal() -> int:
    """La ventana de verdad de la terminal. En Windows Terminal la consola es una ventana invisible
    (PseudoConsoleWindow) que pertenece a la de la terminal (CASCADIA_HOSTING_WINDOW_CLASS)."""
    if os.name != "nt":
        return 0
    try:
        import ctypes
        h = ctypes.windll.kernel32.GetConsoleWindow()
        return (ctypes.windll.user32.GetAncestor(h, 3) or h) if h else 0   # GA_ROOTOWNER
    except Exception:
        return 0


def _titulo_consola() -> str:
    """El título que tenía la pestaña antes de abrir Duende (para dejarlo como estaba al salir)."""
    if os.name != "nt":
        return ""
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(1024)
        ctypes.windll.kernel32.GetConsoleTitleW(buf, 1024)
        return buf.value
    except Exception:
        return ""


EXT_IMAGEN = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif")
MAX_PEGADAS = 4          # imágenes por mensaje
LADO_MAX_IMAGEN = 1600   # una captura 4K se reduce: el modelo la ve igual de bien y gasta mucho menos contexto


def _a_data_url(foto) -> str:
    """Imagen de PIL -> data URL para el modelo (PNG, que no emborrona el texto; JPEG si pesa demasiado)."""
    import base64
    import io
    from PIL import Image
    if getattr(foto, "is_animated", False):
        foto.seek(0)
    if foto.mode in ("RGBA", "LA", "P"):
        foto = foto.convert("RGBA")
        fondo = Image.new("RGB", foto.size, (255, 255, 255))
        fondo.paste(foto, mask=foto.split()[-1])
        foto = fondo
    elif foto.mode != "RGB":
        foto = foto.convert("RGB")
    lado = max(foto.size)
    if lado > LADO_MAX_IMAGEN:
        k = LADO_MAX_IMAGEN / lado
        foto = foto.resize((max(1, round(foto.width * k)), max(1, round(foto.height * k))), Image.LANCZOS)
    buf = io.BytesIO()
    foto.save(buf, "PNG")   # sin optimize: tarda el triple y apenas ahorra (se hace al pulsar la tecla)
    tipo = "png"
    if buf.tell() > 1_500_000:   # una foto: en JPEG pesa la cuarta parte y se ve igual
        buf = io.BytesIO()
        foto.save(buf, "JPEG", quality=88)
        tipo = "jpeg"
    return f"data:image/{tipo};base64," + base64.b64encode(buf.getvalue()).decode()


def _rutas_de_imagen(texto: str) -> list[str]:
    """Si lo pegado son solo rutas de imágenes que existen (un archivo copiado en el Explorador o arrastrado a la
    terminal), las rutas; si hay cualquier otra cosa, ninguna (entonces se pega como texto)."""
    texto = texto.strip()
    if not texto or len(texto) > 4000:
        return []
    if "\n" in texto:   # una ruta por línea
        rutas = [linea.strip().strip('"') for linea in texto.splitlines() if linea.strip()]
    else:               # separadas por espacios, entre comillas si llevan espacios (así las pega al arrastrarlas)
        rutas = [next(x for x in p if x) for p in re.findall(r'"([^"]+)"|\'([^\']+)\'|(\S+)', texto)]
    # una ruta con espacios y sin comillas (Windows Terminal pega así la de un archivo copiado)
    if len(rutas) > 1 and Path(texto.strip('"')).is_file():
        rutas = [texto.strip('"')]
    if not rutas or not all(r.lower().endswith(EXT_IMAGEN) and Path(r).is_file() for r in rutas):
        return []
    return rutas


class _Imagenes(Processor):
    """Las marcas [Imagen #N] de lo pegado, en color dentro de la caja."""

    def apply_transformation(self, ti):
        texto = "".join(f[1] for f in ti.fragments)
        if "[Imagen #" not in texto:
            return Transformation(ti.fragments)
        trozos = explode_text_fragments(ti.fragments)
        for m in re.finditer(r"\[Imagen #\d+\]", texto):
            for i in range(m.start(), min(m.end(), len(trozos))):
                trozos[i] = (trozos[i][0] + " class:imagen", trozos[i][1], *trozos[i][2:])
        return Transformation(trozos)


class _Marcador(Processor):
    """Texto de ayuda dentro de la caja cuando está vacía."""

    def __init__(self, texto):
        self.texto = texto

    def apply_transformation(self, ti):
        if ti.lineno == 0 and not ti.document.text:
            return Transformation(list(ti.fragments) + [("class:placeholder", self.texto())])
        return Transformation(ti.fragments)


class _Completador(Completer):
    """/comandos y @archivos de la carpeta de trabajo."""

    def __init__(self, t: "Terminal"):
        self.t = t

    def get_completions(self, document, complete_event):
        if document.text == self.t.menu_cerrado:   # lo cerraste con Esc: no vuelve hasta que escribas algo más
            return
        antes = document.text_before_cursor
        m = re.match(r"/model[o]? ([^\s]*)$", antes, re.I)
        if m:   # /modelo <id de un modelo bajado>
            actual = config.nombre_modelo(self.t.aj.gguf)
            for nombre, desc, _ in config.modelos_elegibles():
                if nombre.startswith(m.group(1).lower()):
                    yield Completion("/modelo " + nombre, start_position=-len(antes), display=nombre,
                                     display_meta=("(el de ahora) " if nombre == actual else "") + desc)
            return
        if antes.startswith("/") and " " not in antes and "\n" not in antes:
            for cmd, desc in COMANDOS:
                if cmd.startswith(antes.lower()):
                    yield Completion(cmd, start_position=-len(antes), display=cmd, display_meta=desc)
            return
        m = re.search(r'(?:^|\s)@("?)([^\s"@]*)$', antes)
        if m:
            from .sesiones import buscar_rutas
            q = m.group(2)
            for r in buscar_rutas(self.t.ctx.cwd, q, 12):
                ruta = r["ruta"]
                valor = f'"{ruta}"' if " " in ruta else ruta
                yield Completion("@" + valor, start_position=-(len(q) + len(m.group(1)) + 1), display=ruta,
                                 display_meta="carpeta" if r["carpeta"] else "")


class _Titulo(Heading):
    """Títulos de markdown sin cajas ni centrados: en negrita y a la izquierda."""

    def __rich_console__(self, console, options):
        t = self.text.copy()
        t.justify = "left"
        t.stylize("bold #ffbf66" if self.tag in ("h1", "h2") else "bold")
        if self.tag == "h1":
            yield Text("")
        yield t


class _MD(Markdown):
    elements = {**Markdown.elements, "heading_open": _Titulo}


# ------------------------------------------------------------------ la terminal
class Terminal(Oyente):
    def __init__(self, aj, cwd: Path, info: str, servidor, seguir: bool = False, _entrada=None, _salida=None):
        from . import compartidas
        from .cli import Sesion, crear_contexto, leer_memoria
        self.aj, self.info, self.servidor = aj, info, servidor
        self.ctx = crear_contexto(cwd, aj)
        self.ctx.confirmar = self._confirmar
        self.ctx.preguntar = self._preguntar
        self.agente = Agente(config.crear_cliente(aj), aj, self.ctx, self, memoria=leer_memoria())
        self.sesion = Sesion(self.agente)
        self.grabadora = compartidas.Grabadora(self, compartidas.nueva(self.ctx.cwd))
        self.agente.oyente = self.grabadora
        self.agente.leer_notas = self.sacar_notas
        fondo.vigilante(self.ctx).al_aviso = self._aviso_fondo   # lo de segundo plano le avisa al terminar
        self.compartidas = compartidas
        # estado de la pantalla
        self.trabajando = False
        self.fase = ""                  # pensando | escribiendo | herramienta | cargando
        self.t0 = self.t_turno = time.time()
        self.verbo = random.choice(VERBOS)
        self.pens = self.txt = self.extra = ""
        self.tokens = 0
        self.herr: dict | None = None
        self.pens_impreso = False
        self.notas: list[dict] = []
        self.pregunta: dict | None = None
        self.ultima = ""
        self.ctrl_c = self.esc = 0.0
        self._fondo_cache: tuple[float, list] = (0.0, [])   # (cuándo se miró, lo que corre en segundo plano)
        self.menu_cerrado: str | None = None
        self.imagenes: dict[int, str] = {}   # imágenes pegadas (Ctrl+V / Alt+V): número -> data URL
        self.ver_pens = bool(aj.extra.get("ver_pensamiento", False))   # /pensamiento: todo el razonamiento
        # miniaturas Sixel: solo en Windows Terminal (WT_SESSION), que las dibuja desde la 1.22
        self.miniaturas = bool(aj.extra.get("miniaturas", False)) and bool(os.environ.get("WT_SESSION"))
        self._md_cache: tuple[str, int, list] = ("", 0, [])
        self.aviso_pie: tuple[str, float] | None = None   # mensaje corto abajo (texto, hasta cuándo)
        self.hilo: threading.Thread | None = None
        self._candado = threading.Lock()
        self._salida = threading.Lock()
        self._crear_pantalla(_entrada, _salida)
        # pestaña de la terminal: «trabajando / te necesita / listo»; y notificaciones si no estás mirando
        self.estado_fin: str | None = None      # "listo" o "error" hasta que vuelvas a escribir
        self._aviso_turno = False
        self.hwnd_terminal = _ventana_terminal()
        self.titulo_original = _titulo_consola()
        self.entrada.buffer.on_text_changed += self._al_escribir
        if seguir:
            previas = compartidas.listar(1)
            if previas:
                self._retomar_luego = previas[0]

    # ------------------------------------------------------------- pantalla
    def _crear_pantalla(self, entrada_simulada=None, salida_simulada=None):
        self.entrada = TextArea(
            multiline=True, wrap_lines=True, height=D(min=1, max=12), dont_extend_height=True, style="class:entrada",
            history=FileHistory(str(config.HISTORIAL)), completer=ThreadedCompleter(_Completador(self)),
            complete_while_typing=True, focus_on_click=True,
            get_line_prefix=lambda n, w: [("class:prompt", "> ")] if n == 0 and w == 0 else [("", "  ")],
            input_processors=[_Marcador(self._marcador), _Imagenes()])

        def caja(cuerpo):
            estilo = lambda: "class:caja.viva" if self.trabajando else "class:caja"   # noqa: E731
            return HSplit([
                VSplit([Window(width=1, height=1, char="╭", style=estilo), Window(height=1, char="─", style=estilo),
                        Window(width=1, height=1, char="╮", style=estilo)]),
                VSplit([Window(width=1, char="│", style=estilo, dont_extend_height=True),
                        Window(width=1, dont_extend_height=True), cuerpo, Window(width=1, dont_extend_height=True),
                        Window(width=1, char="│", style=estilo, dont_extend_height=True)]),
                VSplit([Window(width=1, height=1, char="╰", style=estilo), Window(height=1, char="─", style=estilo),
                        Window(width=1, height=1, char="╯", style=estilo)]),
            ])

        hay_viva = Condition(lambda: bool(self.trabajando or self.pregunta))
        # la zona de encima de la caja; durante un permiso se enfoca ella (sin cursor) y la caja se esconde
        self.ventana_viva = Window(FormattedTextControl(self._viva, focusable=True, show_cursor=False),
                                   wrap_lines=True, dont_extend_height=True)
        sin_confirmar = Condition(lambda: not (self.pregunta and self.pregunta["tipo"] == "confirmar"))
        hay_fondo = Condition(lambda: bool(self._en_marcha()))
        raiz = HSplit([
            ConditionalContainer(self.ventana_viva, filter=hay_viva),
            ConditionalContainer(Window(FormattedTextControl(self._fila_fondo), dont_extend_height=True),
                                 filter=hay_fondo & sin_confirmar),
            ConditionalContainer(caja(self.entrada), filter=sin_confirmar),
            ConditionalContainer(CompletionsMenu(max_height=8, scroll_offset=1), filter=has_focus(self.entrada)),
            VSplit([Window(FormattedTextControl(self._pie_izq), height=1),
                    Window(FormattedTextControl(self._pie_der), height=1, align=WindowAlign.RIGHT,
                           width=lambda: D.exact(sum(len(t) for _, t in self._pie_der()) + 1))]),
        ], align=VerticalAlign.BOTTOM)   # la caja, siempre abajo del todo (el sitio que sobra va arriba)
        self.app = Application(layout=Layout(raiz, focused_element=self.entrada), key_bindings=self._teclas(),
                               style=ESTILO, full_screen=False, mouse_support=False, refresh_interval=0.15,
                               color_depth=ColorDepth.DEPTH_24_BIT, erase_when_done=True,
                               input=entrada_simulada, output=salida_simulada)   # simuladas: solo en pruebas
        self.app.ttimeoutlen = 0.08   # Esc responde enseguida (y Alt+Enter sigue funcionando)
        self.app.timeoutlen = 0.3     # tras Esc, cuánto espera por si viene otra tecla (Alt+Enter): antes 1 s

    def _en_marcha(self) -> list[dict]:
        """Lo que corre en segundo plano. La pantalla se repinta cada 0.15 s: se mira como mucho una vez por segundo."""
        ahora = time.time()
        if ahora - self._fondo_cache[0] > 1.0:
            try:
                self._fondo_cache = (ahora, fondo.en_marcha(self.ctx))
            except Exception:
                self._fondo_cache = (ahora, [])
        return self._fondo_cache[1]

    def _fila_fondo(self):
        """Encima de la caja: lo que sigue en marcha en segundo plano, para que se vea que de verdad corre."""
        lista = self._en_marcha()
        ancho = self._ancho() - 1
        n = len(lista)
        out = [("class:fondo.titulo", f" ⚙ En segundo plano ({n})"), ("class:pie", "  · /fondo para ver más\n")]
        for p in lista[:3]:
            cmd = " ".join(p["cmd"].split())
            cabeza = f"   {p['id']} · {fondo.duracion(p['segundos'])} · "
            resto = max(10, ancho - len(cabeza))
            cmd = cmd if len(cmd) <= min(50, resto) else cmd[:min(50, resto) - 1] + "…"
            out += [("class:fondo.id", cabeza), ("class:fondo.cmd", cmd)]
            ult = p.get("ultima") or ""
            sitio = ancho - len(cabeza) - len(cmd) - 3
            if ult and sitio > 12:
                out.append(("class:pie", "  › " + (ult if len(ult) <= sitio else ult[:sitio - 1] + "…")))
            out.append(("", "\n"))
        if n > 3:
            out.append(("class:pie", f"   … y {n - 3} más\n"))
        return out

    def _marcador(self) -> str:
        if self.pregunta and self.pregunta["tipo"] == "pregunta":
            return "Escribe tu respuesta o elige una opción arriba"
        if self.trabajando:
            return "Escríbele para decirle algo sin pararlo"
        return 'Pídele algo  (p. ej. «ordena mis descargas por tipo»)'

    def _ancho(self) -> int:
        try:
            return max(40, self.app.output.get_size().columns)
        except Exception:
            return 100

    def invalidar(self):
        try:
            self.app.invalidate()
        except Exception:
            pass

    def _en_ui(self, fn):
        """Ejecuta fn en el hilo de la pantalla (para tocar la caja de texto desde el hilo del agente)."""
        try:
            self.app.loop.call_soon_threadsafe(fn)
        except Exception:
            fn()

    # ------------------------------------------------------------- imprimir encima
    def imprimir(self, *cosas, antes: bool = False):
        buf = StringIO()
        con = Console(file=buf, width=self._ancho(), force_terminal=True, color_system="truecolor", theme=TEMA,
                      highlight=False, legacy_windows=False, emoji=False, soft_wrap=False)
        if antes:
            con.print()
        for c in cosas:
            con.print(c)
        with self._salida:
            sys.stdout.write(buf.getvalue())
            sys.stdout.flush()

    def corto(self, s: str) -> str:
        base = str(self.ctx.cwd).rstrip("\\/")
        return str(s).replace(base + "\\", "").replace(base + "/", "")

    def _md_lineas(self, texto: str, ancho: int) -> list[str]:
        """El markdown (negritas, código, tablas, listas) y las fórmulas ya convertidas, en líneas con colores ANSI."""
        buf = StringIO()
        con = Console(file=buf, width=max(30, ancho), force_terminal=True, color_system="truecolor", theme=TEMA,
                      highlight=False, legacy_windows=False, emoji=False)
        con.print(_MD(formulas.convertir(texto.strip()), code_theme="ansi_dark"))
        lineas = buf.getvalue().rstrip("\n").split("\n")
        while lineas and not lineas[0].strip():
            lineas.pop(0)
        return lineas

    def _bloque_texto(self, texto: str):
        """● y el texto con formato (markdown), sangrado como en Claude Code."""
        lineas = self._md_lineas(texto, self._ancho() - 2)
        punto = "\x1b[38;2;238;232;222m●\x1b[0m "
        salida = "\n".join([punto + lineas[0]] + ["  " + x for x in lineas[1:]]) + "\n" if lineas else ""
        with self._salida:
            sys.stdout.write("\n" + salida)
            sys.stdout.flush()

    # ------------------------------------------------------------- zona viva (encima de la caja)
    def _viva(self):
        if self.pregunta:
            return self._caja_pregunta()
        if not self.trabajando:
            return []
        ancho = self._ancho()
        ahora = time.time()
        out = []
        if self.fase == "escribiendo" and self.txt.strip():
            # con formato mientras escribe (negritas, tablas, código, fórmulas): las últimas líneas ya pintadas.
            # Se vuelve a pintar solo cuando el texto ha crecido (la pantalla se refresca varias veces por segundo)
            texto, alto = self.txt, VIVA_MAX
            if self._md_cache[0] != texto or self._md_cache[1] != ancho:
                try:
                    lineas = self._md_lineas(texto, ancho - 3)
                except Exception:
                    lineas = texto.rstrip().splitlines()
                self._md_cache = (texto, ancho, lineas)
            lineas = self._md_cache[2]
            vista = lineas[-alto:]
            for i, linea in enumerate(vista):
                marca = "\x1b[38;2;238;232;222m●\x1b[0m " if i == 0 and len(lineas) <= alto else "  "
                out += to_formatted_text(ANSI(marca + linea + "\n"))
            out.append(("", "\n"))
        if self.fase == "herramienta" and self.herr:
            punto = "●" if int(ahora * 2.5) % 2 == 0 else " "
            nombre = self._nombre_herr(self.herr["nombre"], self.herr["args"])
            args = self._args(self.herr["nombre"], self.herr["args"], self.herr.get("resumen", ""))
            out += [("class:viva.punto", punto + " "), ("class:viva.herr", nombre),
                    ("class:viva.tenue", (f"({args})" if args else "")[: max(0, ancho - len(nombre) - 4)] + "\n")]
        f = FAROL[int(ahora * 8) % len(FAROL)]
        if self.fase == "cargando":
            etiqueta = self.extra or "Despertando al duende"
        elif self.fase == "herramienta" and self.herr:
            etiqueta = "Trabajando"
        else:
            etiqueta = self.verbo[:1].upper() + self.verbo[1:]
        datos = f" ({ahora - self.t_turno:.0f}s" + (f" · {self.tokens} tok" if self.tokens else "") + " · esc para parar)"
        out += [("class:viva.farol", f"{f} "), ("class:viva.verbo", etiqueta + "…"), ("class:viva.tenue", datos + "\n")]
        if self.fase == "pensando" and self.pens.strip():
            if self.ver_pens:   # /pensamiento: las últimas líneas de lo que va pensando, no solo una
                envuelto = [x for linea in self.pens.strip().splitlines()
                            for x in (textwrap.wrap(linea, max(20, ancho - 4)) or [""])]
                for x in envuelto[-VIVA_MAX:]:
                    out.append(("class:viva.piensa", "  " + x + "\n"))
            else:
                ultima = self.pens.strip().splitlines()[-1]
                out.append(("class:viva.piensa", "  " + ultima[-(ancho - 4):] + "\n"))
        return out

    def _caja_pregunta(self):
        p = self.pregunta
        ancho = min(self._ancho(), 120) - 1
        interior = ancho - 4
        out = [("class:pregunta.borde", "╭" + "─" * (ancho - 2) + "╮\n")]

        def fila(frags):
            largo = sum(len(t) for _, t in frags)
            out.extend([("class:pregunta.borde", "│ ")] + frags +
                       [("", " " * max(0, interior - largo)), ("class:pregunta.borde", " │\n")])

        fila([("class:pregunta.titulo", p["titulo"][:interior])])
        for linea in textwrap.wrap(p.get("texto", ""), interior) if p.get("texto") else []:
            fila([("class:pregunta.texto", linea)])
        if p.get("detalle"):
            fila([])
            for linea in p["detalle"].splitlines()[:8]:
                for trozo in textwrap.wrap(linea, interior - 2) or [""]:
                    fila([("class:pregunta.detalle", "  " + trozo)])
        fila([])
        for i, op in enumerate(p["opciones"]):
            sel = i == p["sel"]
            fila([("class:pregunta.sel" if sel else "class:pregunta.op", (("❯ " if sel else "  ") + f"{i + 1}. {op}")[:interior])])
        if p["tipo"] == "pregunta":
            fila([("class:pregunta.tenue", "  o escribe tu respuesta abajo y pulsa Enter")])
        out.append(("class:pregunta.borde", "╰" + "─" * (ancho - 2) + "╯\n"))
        return out

    def _pie_izq(self):
        if time.time() - self.ctrl_c < 2.5:
            return [("class:pie.aviso", "  Pulsa Ctrl+C otra vez para salir")]
        if self.aviso_pie and time.time() < self.aviso_pie[1]:
            return [("class:pie.aviso", "  " + self.aviso_pie[0])]
        if self.pregunta:
            return [("class:pie", "  ↑↓ elegir · Enter aceptar · Esc " + ("no" if self.pregunta["tipo"] == "confirmar" else "sin respuesta"))]
        if self.trabajando:
            return [("class:pie", "  esc para parar · escribe y Enter: se lo pasa sin pararlo")]
        return [("class:pie", "  ? atajos · / comandos · @ archivos · Alt+V imagen")]

    def _pie_der(self):
        """Estado a la derecha. Si no cabe junto a lo de la izquierda, suelta primero lo menos importante."""
        if self.pregunta:
            return []
        pct = 100 * self.agente.tokens_usados / max(1, self.aj.contexto)
        libre = self.ctx.modo == "libre"
        # (prioridad, estilo, texto): se muestran en este orden, se quitan de la prioridad más alta a la más baja
        partes = [(0, "class:pie.libre" if libre else "class:pie",
                   "⏵⏵ libre: no pregunta (shift+tab)" if libre else "con permiso (shift+tab)"),
                  (3, "class:pie", f" · pensar {modo_pensar(self.aj.pensar, getattr(self.aj, 'pensar_auto', False))}")]
        if self.agente.ultima_velocidad:
            # la velocidad va antes que «pensar» si no cabe todo; corta: «lee 623 · 54 tok/s»
            lee = getattr(self.agente, "ultima_lectura", 0)
            partes.append((2, "class:pie", (f" · lee {lee:.0f} · {self.agente.ultima_velocidad:.0f} tok/s"
                                            if lee else f" · {self.agente.ultima_velocidad:.0f} tok/s")))
        partes.append((1, "class:pie.aviso" if pct > 75 else "class:pie", f" · {pct:.0f}% contexto  "))
        sitio = self._ancho() - sum(len(t) for _, t in self._pie_izq()) - 2
        while partes and sum(len(t) for _, _, t in partes) > sitio:
            partes.remove(max(partes, key=lambda x: x[0]))
        return [(e, t.lstrip(" ·") if i == 0 else t) for i, (_, e, t) in enumerate(partes)]

    # ------------------------------------------------------------- teclas
    def _teclas(self) -> KeyBindings:
        kb = KeyBindings()
        pregunta = Condition(lambda: self.pregunta is not None)
        vacia = Condition(lambda: not self.entrada.text)

        @kb.add("enter")
        def _(e):
            b = self.entrada.buffer
            cs = b.complete_state
            if cs and cs.completions:   # con la lista abierta, Enter elige (la marcada o la primera)
                elegida = cs.current_completion or cs.completions[0]
                b.apply_completion(elegida)
                if not elegida.text.startswith("/"):
                    return   # una @ruta: se queda escrita para seguir
                cmd = elegida.text
                if cmd.startswith("/modelo "):   # /modelo <id>: elegido de la lista → ya
                    b.append_to_history()
                    b.reset()
                    self._enviar(cmd)
                elif cmd not in ("/seguir", "/aprende", "/pensar", "/modo", "/imagen", "/cd", "/mal", "/perfil", "/modelo"):
                    b.append_to_history()
                    b.reset()
                    self._enviar(cmd)
                else:
                    b.insert_text(" ")
                return
            if self.pregunta:
                p = self.pregunta
                if p["tipo"] == "pregunta" and b.text.strip():
                    respuesta = b.text.strip()
                    b.reset()
                    self._responder(respuesta)
                else:
                    self._responder(p["sel"])
                return
            texto = b.text
            if texto.endswith("\\"):   # «\» al final + Enter = nueva línea, como en Claude Code
                b.delete_before_cursor(1)
                b.insert_text("\n")
                return
            if not texto.strip():
                return
            b.append_to_history()
            b.reset()
            self._enviar(texto)

        @kb.add("escape", "enter")
        @kb.add("escape", "c-j")   # Ctrl+Enter si el parche de Windows no llega a aplicarse: nueva línea, sin parar
        @kb.add("c-j")
        def _(e):
            self.entrada.buffer.insert_text("\n")

        @kb.add("escape")
        def _(e):
            b = self.entrada.buffer
            if self.pregunta:
                p = self.pregunta
                self._responder(len(p["opciones"]) - 1 if p["tipo"] == "confirmar" else "")
            elif b.complete_state:
                self.menu_cerrado = b.text
                b.cancel_completion()
            elif self.trabajando:
                self.ctx.datos["cancelar"] = True
                self.extra = "parando"
            elif b.text:
                if time.time() - self.esc < 0.8:
                    b.reset()
                self.esc = time.time()

        @kb.add("up", filter=pregunta)
        def _(e):
            self.pregunta["sel"] = (self.pregunta["sel"] - 1) % len(self.pregunta["opciones"])

        @kb.add("down", filter=pregunta)
        def _(e):
            self.pregunta["sel"] = (self.pregunta["sel"] + 1) % len(self.pregunta["opciones"])

        for d in "123456789":
            @kb.add(d, filter=pregunta & vacia)
            def _(e, d=d):
                i = int(d) - 1
                if i < len(self.pregunta["opciones"]):
                    self._responder(i)

        @kb.add("s-tab")
        def _(e):
            self.ctx.modo = "libre" if self.ctx.modo == "normal" else "normal"

        # pegar una imagen del portapapeles. Windows Terminal se queda Ctrl+V para pegar texto (y si solo hay una
        # imagen no manda nada), así que Alt+V es la que funciona siempre, como en Claude Code para Windows
        @kb.add("c-v")
        def _(e):
            if not self._pegar_imagen():
                try:
                    import pyperclip
                    texto = pyperclip.paste()
                except Exception:
                    texto = ""
                if texto:
                    e.current_buffer.insert_text(texto.replace("\r\n", "\n"))

        @kb.add("escape", "v")
        def _(e):
            if not self._pegar_imagen():
                self.aviso_pie = ("No hay ninguna imagen en el portapapeles (haz una captura con Win+Shift+S)", time.time() + 3)

        # lo que pega la terminal (Ctrl+V en Windows Terminal, clic derecho, arrastrar un archivo): si es la ruta de
        # una imagen (un archivo copiado en el Explorador o arrastrado), se convierte en [Imagen #N]; si llega vacío
        # (había una imagen y no texto), se mira el portapapeles; si no, se pega el texto como siempre
        @kb.add(Keys.BracketedPaste)
        def _(e):
            datos = e.data.replace("\r\n", "\n").replace("\r", "\n")
            if not datos.strip():
                if not self._pegar_imagen():
                    self.aviso_pie = ("Para pegar una captura, usa Alt+V", time.time() + 3)
                return
            rutas = _rutas_de_imagen(datos)
            if rutas and self._pegar_imagen(rutas):
                return
            self.entrada.buffer.insert_text(datos)

        @kb.add("c-c")
        def _(e):
            b = self.entrada.buffer
            if self.pregunta:
                self._responder(len(self.pregunta["opciones"]) - 1 if self.pregunta["tipo"] == "confirmar" else "")
            elif b.text:
                b.reset()
            elif self.trabajando:
                self.ctx.datos["cancelar"] = True
                self.extra = "parando"
            elif time.time() - self.ctrl_c < 2.5:
                e.app.exit()
            else:
                self.ctrl_c = time.time()

        @kb.add("c-o")   # como en Claude Code: ver / ocultar el pensamiento
        def _(e):
            self._alternar_pensamiento()

        @kb.add("c-d")
        def _(e):
            if not self.entrada.text and not self.trabajando:
                e.app.exit()

        return kb

    # ------------------------------------------------------------- enviar
    def _eco(self, texto: str, nota: bool = False):
        lineas = texto.strip().splitlines() or [""]
        t = Text("> " + lineas[0], style="texto2")
        for linea in lineas[1:]:
            t.append("\n  " + linea)
        cosas = [t]
        if nota:
            cosas.append(Text("  ╰  nota: la leerá en el siguiente paso, sin pararse", style="tenue"))
        self.imprimir(*cosas, antes=True)

    def _enviar(self, texto: str):
        texto = texto.strip()
        pegadas = self._sacar_imagenes(texto)
        if not self.trabajando:
            self.imagenes.clear()   # las que siguen en el texto ya van en `pegadas`; las borradas no se mandan
        if self.trabajando:
            if pegadas:   # las notas a mitad son solo texto: la imagen, en cuanto termine
                self.imprimir(Text("  ╰  las imágenes se las paso cuando termine (te lo dejo escrito)", style="tenue"))
                self._en_ui(lambda: self._poner_texto(texto))
                return
            if texto.startswith("/"):
                self.imprimir(Text(f"  ╰  {texto}: los comandos, cuando termine (te lo dejo escrito)", style="tenue"))
                self._en_ui(lambda: self._poner_texto(texto))
                return
            self._nota(texto)
            return
        if texto == "?":
            self._ayuda()
            return
        self._eco(texto)
        if texto.startswith("!"):
            self._lanzar(self._terminal_directa, texto[1:])
            return
        aprender = False
        imagenes = None
        if texto.startswith("/"):
            r = self._comando(texto)
            if r is None:
                return
            texto, imagenes, aprender = r
        if pegadas:
            imagenes = (imagenes or []) + pegadas
        self._lanzar(self._turno, texto, imagenes, False, aprender)

    # ------------------------------------------------------------- imágenes pegadas
    def _pegar_imagen(self, rutas: list[str] | None = None) -> bool:
        """Mete en la caja «[Imagen #N]» por cada imagen: las de `rutas`, o si no las del portapapeles (una captura,
        o archivos de imagen copiados en el Explorador). Devuelve False si no hay ninguna."""
        try:
            from PIL import Image, ImageGrab
            contenido = rutas if rutas is not None else ImageGrab.grabclipboard()
        except Exception:
            return False
        fotos = []
        if isinstance(contenido, list):   # archivos (copiados en el Explorador, arrastrados o pegados como ruta)
            for ruta in contenido:
                if len(fotos) >= MAX_PEGADAS:
                    break
                if str(ruta).lower().endswith(EXT_IMAGEN):
                    try:
                        foto = Image.open(ruta)
                        foto.load()
                        fotos.append(foto)
                    except Exception:
                        pass
        elif contenido is not None:
            fotos.append(contenido)
        if not fotos:
            return False
        b = self.entrada.buffer
        for foto in fotos:
            try:
                url = _a_data_url(foto)
            except Exception:
                continue
            n = max(self.imagenes, default=0) + 1
            self.imagenes[n] = url
            hueco = "" if not b.text or b.document.char_before_cursor in " \n" else " "
            b.insert_text(f"{hueco}[Imagen #{n}] ")
        self.aviso_pie = (f"{len(fotos)} imágenes pegadas" if len(fotos) > 1 else "Imagen pegada: la verá al enviar",
                          time.time() + 2.5)
        self.invalidar()
        return True

    def _sacar_imagenes(self, texto: str) -> list[str]:
        """Las imágenes cuyo «[Imagen #N]» sigue en el texto (si borras la marca, no se manda)."""
        numeros = [int(x) for x in re.findall(r"\[Imagen #(\d+)\]", texto)]
        return [self.imagenes[n] for n in dict.fromkeys(numeros) if n in self.imagenes]

    def _poner_texto(self, texto: str):
        b = self.entrada.buffer
        b.text = (texto + " " + b.text).strip() if b.text else texto
        b.cursor_position = len(b.text)
        self.invalidar()

    def _nota(self, texto: str):
        nota = {"id": uuid.uuid4().hex[:8], "texto": texto}
        with self._candado:
            self.notas.append(nota)
        self._eco(texto, nota=True)
        try:
            self.grabadora.sesion.cerrar_trozo()
            self.grabadora.sesion.emitir("nota", id=nota["id"], texto=texto)
        except Exception:
            pass

    def sacar_notas(self, solo_mirar: bool = False) -> list[dict]:
        with self._candado:
            if solo_mirar:
                return list(self.notas)
            notas, self.notas = self.notas, []
            return notas

    def _lanzar(self, fn, *args):
        self.trabajando = True
        self.estado_fin, self._aviso_turno = None, False
        self.t_turno = self.t0 = time.time()
        self.fase, self.extra, self.tokens, self.pens, self.txt, self.herr = "pensando", "", 0, "", "", None
        self.verbo = random.choice(VERBOS)
        self.hilo = threading.Thread(target=fn, args=args, daemon=True)
        self.hilo.start()
        self.invalidar()

    def _terminal_directa(self, orden: str):
        try:
            p = subprocess.run(["powershell", "-NoProfile", "-Command", orden] if os.name == "nt" else ["bash", "-c", orden],
                               cwd=str(self.ctx.cwd), capture_output=True, text=True, encoding="utf-8", errors="replace")
            salida = (p.stdout + p.stderr).rstrip() or "(sin salida)"
            lineas = salida.splitlines()
            texto = Text("\n".join("  ╰  " + x if i == 0 else "     " + x for i, x in enumerate(lineas[-40:])), style="tenue")
            self.imprimir(texto)
            self.agente.mensajes.append({"role": "user", "content": f"[El usuario ejecutó en la terminal: {orden}]\n{salida[-4000:]}"})
            self.agente.mensajes.append({"role": "assistant", "content": "Visto."})
        finally:
            self.trabajando = False
            self.invalidar()

    # ------------------------------------------------------------- el turno (en su hilo)
    def _turno(self, texto: str, imagenes, desde_notas: bool, aprender: bool, fondo_resumen: list[str] | None = None):
        from .cli import reparar_historial
        sm = self.grabadora.sesion
        final = ""
        bloqueada = False
        try:
            if self.servidor is not None and not self.servidor.vivo():
                self.fase, self.extra = "cargando", "Despertando al duende (cargando el modelo)"
                ok = self.servidor.arrancar(None, esperar=lambda t: setattr(self, "extra", "Despertando al duende: " + t))
                if not ok:
                    self.imprimir(Text("  ╰  No he podido arrancar el modelo (mira ~/.duende/logs/servidor.log)", style="mal"))
                    return
                self.fase, self.extra = "pensando", ""
            sm.agente = self.agente
            sm.bloquear("pc")
            bloqueada = True
            if not sm.titulo:
                sm.titulo = texto.strip().splitlines()[0][:60]
            if fondo_resumen:   # lo despertó un proceso de fondo: se apunta como aviso, no como mensaje tuyo
                sm.emitir("usuario", texto="\n".join(fondo_resumen), imagenes=[], archivos=[], fondo=fondo_resumen)
            elif not desde_notas:
                sm.emitir("usuario", texto=texto, imagenes=[], archivos=[])
            if aprender:
                self.ctx.datos["aprender_autorizado"] = True
            final = self.agente.turno(texto, imagenes)
            self.ultima = final or self.ultima
        except Exception as e:
            self._aviso_turno = True
            self.imprimir(Text(f"  ╰  Error interno: {e.__class__.__name__}: {e}", style="mal"))
        finally:
            self.ctx.datos["aprender_autorizado"] = False
            reparar_historial(self.agente)
            if bloqueada:
                try:
                    sm.cerrar_trozo()
                    sm.emitir("fin", final=final or "", tokens=self.agente.tokens_usados, contexto=self.aj.contexto,
                              velocidad=round(self.agente.ultima_velocidad, 1))
                    sm.guardar()
                except Exception:
                    pass
                sm.desbloquear()
            try:
                self.sesion.guardar()
            except Exception:
                pass
            cancelado = bool(self.ctx.datos.get("cancelar"))
            # la pestaña dice «listo» (o «ha fallado») hasta que vuelvas a escribir; si tardó y no miras, aviso de Windows
            fallo = not final and self._aviso_turno
            self.estado_fin = None if cancelado else ("error" if fallo else "listo")
            if not cancelado and time.time() - self.t_turno >= AVISO_FIN_SEGUNDOS:
                primera = next((x.strip("#*> ").strip() for x in (final or "").splitlines() if x.strip()), "")
                self._avisar_pc("Duende: ha fallado" if fallo else "Duende ha terminado",
                                primera or ("Mira la terminal" if fallo else "Ya está"))
            self.trabajando = False
            self.fase, self.herr, self.txt, self.pens, self.extra = "", None, "", "", ""
            pendientes = self.sacar_notas()
            if pendientes:
                ids = [n["id"] for n in pendientes]
                junto = "\n".join(n["texto"] for n in pendientes)
                if cancelado:   # lo has parado: tus notas vuelven a la caja, por si quieres mandarlas
                    try:
                        sm.emitir("nota_leida", ids=ids, descartadas=True)
                    except Exception:
                        pass
                    self._en_ui(lambda: self._poner_texto(junto.replace("\n", " ")))
                else:           # llegaron justo al acabar: las atiende ahora
                    self.grabadora.notas_leidas(ids)
                    self._en_ui(lambda: self._lanzar(self._turno, junto, None, True, False))
            elif not cancelado and fondo.hay_avisos(self.ctx):
                self._en_ui(self._despertar_por_aviso)   # algo de fondo acabó justo al terminar: se lo cuenta ahora
            self.invalidar()

    # ------------------------------------------------------------- Oyente (lo llama el agente)
    def inicio_paso(self, n):
        self.t0 = time.time()
        self.fase, self.pens, self.txt, self.pens_impreso = "pensando", "", "", False
        self.verbo = random.choice(VERBOS)
        self.invalidar()

    def pensamiento(self, trozo):
        self.pens += trozo
        self.tokens += 1

    def texto(self, trozo):
        if self.fase != "escribiendo":
            if not trozo.strip() and not self.txt:
                return
            self._cerrar_pensamiento()
            self.fase = "escribiendo"
        self.txt += trozo
        self.tokens += 1

    def preparando_herramienta(self, nombre):
        self._cerrar_pensamiento()
        self._volcar_texto()
        self.fase = "herramienta"
        self.herr = {"nombre": nombre, "args": {}, "resumen": ""}

    def fin_respuesta(self, r: Respuesta):
        self._cerrar_pensamiento()
        self._volcar_texto()

    def herramienta_inicio(self, nombre, args, resumen):
        self.fase = "herramienta"
        self.herr = {"nombre": nombre, "args": args or {}, "resumen": resumen}
        self.t0 = time.time()
        if nombre == "run_command" and (args or {}).get("admin"):   # la ventana de Windows puede salir detrás
            self._avisar_pc("Duende necesita permiso de administrador",
                            "Acepta la ventana de Windows (si no la ves, mira en la barra de tareas)")

    def herramienta_fin(self, nombre, args, res: Resultado, segundos):
        self.imprimir(*self._lineas_herramienta(nombre, args or {}, res, segundos), antes=True)
        if res.imagenes and not res.error:
            self._mostrar_imagenes(nombre, args or {}, res.imagenes)

    def _mostrar_imagenes(self, nombre: str, args: dict, imagenes: list[str]):
        """Cada imagen que ha visto: guardada en ~/.duende/imagenes, con un enlace (Ctrl+clic la abre) y una miniatura."""
        import base64
        miniatura = self.miniaturas and nombre in ("screenshot", "show_image", "browser", "read_file")
        for url in imagenes[:4]:
            try:
                if nombre == "read_file" and args.get("path"):   # una imagen tuya: el enlace va a la original
                    ruta = Path(args["path"])
                    ruta = ruta if ruta.is_absolute() else Path(self.ctx.cwd) / ruta
                else:
                    ruta = imagenes_terminal.guardar(url, NOMBRES.get(nombre, nombre))
                if ruta is None:
                    continue
                datos = base64.b64decode(url.split(",", 1)[1]) if "," in url else ruta.read_bytes()
                gris, fin = "\x1b[38;2;127;119;108m", "\x1b[0m"
                linea = (f"     {gris}🖼 {fin}\x1b[38;2;255;191;102;4m"
                         + imagenes_terminal.enlace(ruta, self.corto(str(ruta))) + fin
                         + f"{gris}  (Ctrl+clic para abrirla){fin}\n")
                dibujo = imagenes_terminal.sixel(datos) if miniatura else ""
                with self._salida:
                    sys.stdout.write(linea + ("     " + dibujo + "\n" if dibujo else ""))
                    sys.stdout.flush()
            except Exception:
                pass

    def aviso(self, texto):
        self._aviso_turno = True   # error del modelo, límite de pasos...: si no contesta nada, la pestaña dice «ha fallado»
        self.imprimir(Text("  ╰  " + texto, style="aviso"))

    def compactando(self):
        self.imprimir(Text("✻ La conversación es muy larga: resumo lo anterior para seguir…", style="aviso"), antes=True)

    def notas_leidas(self, ids):
        n = len(list(ids))
        self.imprimir(Text("  ╰  ha leído tu nota" if n == 1 else f"  ╰  ha leído tus {n} notas", style="musgo"))

    # ------------------------------------------------------------- pestaña de la terminal y avisos de Windows
    def _mirando(self) -> bool:
        """¿Tiene delante la ventana de la terminal? (no se sabe qué pestaña; si no se sabe, se supone que no)."""
        if not self.hwnd_terminal:
            return False
        try:
            import ctypes
            return ctypes.windll.user32.GetForegroundWindow() == self.hwnd_terminal
        except Exception:
            return False

    def _avisar_pc(self, titulo: str, texto: str):
        """Notificación de Windows, solo si no está mirando la terminal (y no las ha quitado: avisos_pc)."""
        if not getattr(self.aj, "avisos_pc", True) or self._mirando():
            return
        from .avisos import notificar
        threading.Thread(target=notificar, args=(titulo, " ".join(texto.split())[:200]), daemon=True).start()

    def _estado_pestana(self) -> tuple[str, int, int]:
        """(título de la pestaña, estado del círculo de progreso de Windows Terminal, valor)."""
        carpeta = self.ctx.cwd.name or str(self.ctx.cwd)
        if self.pregunta:
            return f"✋ Duende · te necesita · {carpeta}", 4, 100   # 4 = en pausa (amarillo)
        if self.trabajando:
            giro = FAROL[int(time.time() * 4) % len(FAROL)]
            if self.fase == "herramienta" and self.herr:
                que = NOMBRES.get(self.herr["nombre"], self.herr["nombre"]).lower()
            else:
                que = {"pensando": "pensando", "escribiendo": "escribiendo",
                       "cargando": "cargando el modelo"}.get(self.fase, "trabajando")
            return f"{giro} Duende · {que} · {carpeta}", 3, 0      # 3 = sin fin (da vueltas)
        if self.estado_fin == "listo":
            return f"✓ Duende · listo · {carpeta}", 0, 0
        if self.estado_fin == "error":
            return f"⚠ Duende · ha fallado · {carpeta}", 2, 100    # 2 = error (rojo)
        return f"✦ Duende · {carpeta}", 0, 0

    async def _bucle_pestana(self):
        """Pone el título y el círculo de la pestaña cuando cambian (corre en el bucle de la pantalla)."""
        import asyncio
        titulo = progreso = None
        while True:
            try:
                t, p, v = self._estado_pestana()
                out = self.app.output
                if t != titulo:
                    out.set_title(t)
                    titulo = t
                if (p, v) != progreso:   # solo al cambiar: reenviarlo reinicia la animación
                    out.write_raw(f"\x1b]9;4;{p};{v}\x07")
                    progreso = (p, v)
                out.flush()
            except Exception:
                pass
            await asyncio.sleep(0.25)

    def _al_escribir(self, _buffer=None):
        if self.estado_fin and self.entrada.text:   # ya lo ha visto: fuera el «listo»
            self.estado_fin = None

    # ------------------------------------------------------------- procesos en segundo plano
    def aviso_fondo(self, avisos):
        """Le ha llegado a mitad de trabajo (lo llama el agente al meterlo en la conversación)."""
        self._mostrar_avisos(avisos)

    def _mostrar_avisos(self, avisos):
        self.imprimir(*[Text("⚙ En segundo plano: " + fondo.resumen(a), style="aviso" if fondo.es_malo(a) else "musgo")
                        for a in avisos], antes=True)
        aviso = fondo.para_windows(avisos)
        if aviso and getattr(self.aj, "avisos_fondo", True):
            from .avisos import notificar
            threading.Thread(target=notificar, args=aviso, daemon=True).start()

    def _aviso_fondo(self):
        """Lo llama el vigilante (desde su hilo) cuando un proceso de fondo termina o dice lo vigilado."""
        self._en_ui(self._despertar_por_aviso)

    def _despertar_por_aviso(self):
        if self.trabajando:   # el agente lo recoge entre paso y paso
            return
        avisos = fondo.vigilante(self.ctx).sacar()
        if not avisos:
            return
        self._mostrar_avisos(avisos)
        self._lanzar(self._turno, fondo.texto_para_modelo(avisos), None, True, False,
                     [fondo.resumen(a) for a in avisos])

    def _cerrar_pensamiento(self):
        if self.pens.strip() and not self.pens_impreso:
            self.pens_impreso = True
            dur = time.time() - self.t0
            if self.ver_pens:   # /pensamiento: todo lo que ha pensado, en gris y sangrado
                t = Text(f"✻ Pensamiento ({dur:.0f} s)", style="tenue")
                cuerpo = Text("\n".join("  " + x for x in self.pens.strip().splitlines()), style="#8f877b italic")
                self.imprimir(t, cuerpo, antes=True)
            elif dur >= 1.5:
                self.imprimir(Text(f"✻ Pensó {dur:.0f} s  (Ctrl+O para verlo)", style="tenue"), antes=True)

    def _volcar_texto(self):
        if self.txt.strip():
            texto, self.txt = self.txt, ""
            self._bloque_texto(texto)
        else:
            self.txt = ""

    # ------------------------------------------------------------- cómo se ve cada herramienta
    def _nombre_herr(self, nombre: str, args: dict) -> str:
        if nombre == "skill" and args.get("action") == "save":
            return "Aprender"
        if nombre == "skill" and args.get("action") == "import":
            return "Instalar habilidad"
        if nombre == "run_command" and args.get("admin"):
            return "Terminal (administrador)"
        return NOMBRES.get(nombre, nombre)

    def _args(self, nombre: str, a: dict, resumen: str = "") -> str:
        if nombre in ("read_file", "write_file", "edit_file", "list_dir") and a.get("path"):
            return self.corto(a["path"])
        if nombre == "find_files":
            return str(a.get("pattern", ""))
        if nombre == "grep":
            return f'"{a.get("pattern", "")}"' + (f" en {self.corto(a['path'])}" if a.get("path") else "")
        if nombre == "run_command":
            return str(a.get("command", "")).replace("\n", " ⏎ ")
        if nombre in ("web_search", "recall"):
            return f'"{a.get("query", "")}"'
        if nombre in ("web_fetch", "show_image"):
            return str(a.get("url") or a.get("path") or "")
        if nombre == "skill":
            return str(a.get("name") or a.get("action") or "")
        if nombre == "memory":
            return str(a.get("action", "")) + (f": {a['text']}" if a.get("text") else "")
        if nombre == "todo":
            return ""
        if nombre == "ask_user":
            return str(a.get("question", ""))
        if nombre in ("computer", "browser", "windows", "clipboard", "process"):
            partes = [str(a.get(k)) for k in ("action", "url", "title", "text", "element", "id") if a.get(k) not in (None, "")]
            return " ".join(partes)[:120]
        return self.corto(resumen or "")

    def _lineas_herramienta(self, nombre: str, args: dict, res: Resultado, segundos: float) -> list:
        ancho = self._ancho()
        t = Text()
        t.append("● ", style="mal" if res.error else "musgo")
        t.append(self._nombre_herr(nombre, args), style="herr")
        a = self._args(nombre, args)
        if a:
            t.append(f"({a[: max(10, ancho - len(self._nombre_herr(nombre, args)) - 6)]})", style="texto2")
        t.no_wrap, t.overflow = True, "ellipsis"
        out = [t]
        pre, sangria = "  ╰  ", "     "
        txt = (res.texto or "").strip()
        vista = res.vista or {}
        seg = f"  {segundos:.1f} s" if segundos >= 1 else ""
        if res.error:
            primera = txt.splitlines()[0] if txt else "error"
            if primera.startswith("El usuario NO ha permitido"):
                primera = "No lo has permitido"
            elif primera.startswith("El usuario NO ha dado permiso de administrador"):
                primera = "No has dado permiso de administrador"
            elif "cancelado" in primera and primera.startswith(("[Proceso detenido", "Cancelado")):
                primera = "Parado"
            elif primera.startswith("[Proceso detenido: pasó el límite"):
                primera = primera.strip("[]").split(".")[0]
            out.append(Text(pre + self.corto(primera)[:300], style="mal"))
            return out
        if vista.get("todo"):
            for i, item in enumerate(vista["todo"]):
                estado = item.get("status")
                marca, estilo = {"done": ("☒", "#857d72 strike"), "in_progress": ("◼", "farol2")}.get(estado, ("☐", "texto2"))
                out.append(Text((pre if i == 0 else sangria) + f"{marca} {item.get('text', '')}", style=estilo))
            return out
        if vista.get("diff"):
            mas, menos = vista.get("mas", 0), vista.get("menos", 0)
            if nombre == "write_file" and not menos:
                resumen = f"Escritas {mas} líneas"
            else:
                resumen = f"{mas} línea{'s' if mas != 1 else ''} añadida{'s' if mas != 1 else ''}, {menos} quitada{'s' if menos != 1 else ''}"
            out.append(Text(pre + resumen, style="tenue"))
            out += self._lineas_diff(vista["diff"], ancho)
            return out
        if nombre == "ask_user":
            out.append(Text(pre + txt.replace("Respuesta del usuario: ", "Respuesta: "), style="texto2"))
            return out
        if vista.get("habilidad"):
            h = vista["habilidad"]
            verbo = {"save": "Aprendida" if h.get("nueva") else "Actualizada",
                     "import": "Instalada" if h.get("nueva") else "Actualizada"}.get(h.get("accion"), "Abierta")
            out.append(Text(pre + f"{verbo}: {h.get('nombre', '')}" + (f" · {h['descripcion']}" if h.get("descripcion") else ""),
                            style="tenue"))
            return out
        if vista.get("recuerdos") is not None:
            recs = vista["recuerdos"]
            if not recs:
                out.append(Text(pre + "nada en conversaciones anteriores", style="tenue"))
            for i, g in enumerate(recs[:4]):
                out.append(Text((pre if i == 0 else sangria) + f"«{g['titulo']}» · {g['fecha']}", style="texto2"))
            return out
        if nombre in ("run_command", "process"):
            lineas = [x for x in txt.splitlines() if x.strip()]
            pie = lineas[-1] if lineas and lineas[-1].startswith("[") else ""
            cuerpo = lineas[:-1] if pie else lineas
            mostrar = cuerpo[-5:]
            if len(cuerpo) > 5:
                out.append(Text(pre + f"… {len(cuerpo) - 5} líneas antes", style="tenue"))
            for i, x in enumerate(mostrar):
                out.append(Text(((pre if i == 0 and len(cuerpo) <= 5 else sangria) + x)[:ancho - 1], style="tenue"))
            if pie:
                out.append(Text((sangria if mostrar else pre) + pie, style="tenue"))
            return out
        resumen = resumen_resultado(nombre, res.texto) or (txt.splitlines()[0][:200] if txt else "hecho")
        out.append(Text(pre + self.corto(resumen) + seg, style="tenue"))
        return out

    def _lineas_diff(self, diff: str, ancho: int, maximo: int = 18) -> list:
        out, viejo, nuevo, n = [], 0, 0, 0
        lineas = [x for x in diff.splitlines() if not x.startswith(("---", "+++"))]
        for linea in lineas:
            m = re.match(r"@@ -(\d+)(?:,\d+)? \+(\d+)", linea)
            if m:
                if out:
                    out.append(Text("       ⋮", style="tenue"))
                viejo, nuevo = int(m.group(1)), int(m.group(2))
                continue
            if n >= maximo:
                resto = sum(1 for x in lineas[lineas.index(linea):] if x[:1] in "+-")
                if resto:
                    out.append(Text(f"     … {resto} cambios más", style="tenue"))
                break
            if linea.startswith("+"):
                t = Text(f"     {nuevo:>4} + {linea[1:]}".ljust(ancho - 1), style="#9fcb84 on #1e2c19")
                nuevo += 1
            elif linea.startswith("-"):
                t = Text(f"     {viejo:>4} - {linea[1:]}".ljust(ancho - 1), style="#ef8f7d on #34201b")
                viejo += 1
            else:
                t = Text(f"     {nuevo:>4}   {linea[1:]}", style="tenue")
                viejo, nuevo = viejo + 1, nuevo + 1
            t.no_wrap, t.overflow = True, "ellipsis"
            out.append(t)
            n += 1
        return out

    # ------------------------------------------------------------- permisos y preguntas (desde el hilo del agente)
    def _esperar(self, p: dict):
        p.update(sel=0, evento=threading.Event(), respuesta=None)
        self.pregunta = p
        self._avisar_pc("Duende te necesita", (p.get("texto") if p["tipo"] == "confirmar" else p.get("titulo")) or "")
        if p["tipo"] == "confirmar":
            self._en_ui(lambda: self.app.layout.focus(self.ventana_viva))
        self.invalidar()
        p["evento"].wait(timeout=1800)
        self.pregunta = None
        self._en_ui(lambda: self.app.layout.focus(self.entrada))
        self.invalidar()
        return p["respuesta"]

    def _responder(self, valor):
        p = self.pregunta
        if p and not p["evento"].is_set():
            p["respuesta"] = valor
            p["evento"].set()

    def _confirmar(self, titulo: str, detalle: str) -> bool:
        r = self._esperar({"tipo": "confirmar", "titulo": "¿Le dejas hacer esto?", "texto": titulo, "detalle": detalle,
                           "opciones": ["Sí", "Sí, y no vuelvas a preguntar en esta sesión", "No"]})
        if r == 1:
            self.ctx.modo = "libre"
            self.imprimir(Text("  ╰  modo libre: ya no te preguntará en esta sesión (shift+tab para volver)", style="tenue"))
        return r in (0, 1)

    def _preguntar(self, pregunta: str, opciones: list) -> str:
        r = self._esperar({"tipo": "pregunta", "titulo": pregunta, "opciones": list(opciones or [])})
        return opciones[r] if isinstance(r, int) and opciones and 0 <= r < len(opciones) else (r or "")

    # ------------------------------------------------------------- comandos
    def _ayuda(self):
        t = Text.from_markup(AYUDA)
        for cmd, desc in COMANDOS:
            t.append(f"\n  {cmd:<17}", style="farol2")
            t.append(desc, style="texto2")
        self.imprimir(t, antes=True)

    def _comando(self, texto: str):
        """Hace el comando. Devuelve (texto, imágenes, aprender) si hay que mandarle algo al modelo."""
        from .cli import Sesion, _sin_imagenes, imagen_url, leer_memoria
        cmd, _, resto = texto.partition(" ")
        cmd, resto = cmd.lower(), resto.strip()
        ag, ctx, aj = self.agente, self.ctx, self.aj
        di = lambda s, estilo="tenue": self.imprimir(Text("  ╰  " + s, style=estilo))   # noqa: E731
        if cmd in ("/salir", "/exit", "/quit"):
            self.app.exit()
        elif cmd in ("/ayuda", "/help"):
            self._ayuda()
        elif cmd == "/nuevo":
            ag.reiniciar(leer_memoria())
            self.sesion = Sesion(ag)
            self.grabadora.cambiar(self.compartidas.nueva(ctx.cwd))
            di("conversación nueva")
        elif cmd == "/conversaciones":
            lista = self.compartidas.listar(15)
            if not lista:
                di("aún no hay conversaciones guardadas")
            t = Text()
            for i, sm in enumerate(lista, 1):
                actual = "  ← esta" if sm.id == self.grabadora.sesion.id else ""
                t.append(f"{'  ╰  ' if i == 1 else '     '}{i:>2}. {(sm.titulo or 'sin título')[:60]}", style="texto2")
                t.append(f"  · {self.compartidas.hace(sm.actualizada)}{actual}\n", style="tenue")
            if lista:
                t.append("     /seguir N para retomar una", style="tenue")
                self.imprimir(t)
        elif cmd == "/seguir":
            lista = self.compartidas.listar(15)
            try:
                elegida = lista[int(resto) - 1] if resto else (lista[0] if lista else None)
            except (ValueError, IndexError):
                elegida = next((x for x in lista if x.id.startswith(resto)), None)
            if elegida is None:
                di("no la encuentro; mira /conversaciones", "mal")
            else:
                self.imprimir(*self.retomar(elegida))
        elif cmd == "/modo":
            ctx.modo = "libre" if (resto or ("libre" if ctx.modo == "normal" else "normal")) == "libre" else "normal"
            di(f"modo {ctx.modo}" + ("  (no preguntaré nada)" if ctx.modo == "libre" else "  (preguntaré antes de lo peligroso)"), "farol2")
        elif cmd == "/pensar":
            elegido = resto.lower()
            if elegido not in ("auto", "siempre", "nunca"):
                elegido = {"auto": "siempre", "siempre": "nunca", "nunca": "auto"}[modo_pensar(aj.pensar, aj.pensar_auto)]
            aj.pensar, aj.pensar_auto = elegido != "nunca", elegido == "auto"
            di("pensar: " + {"auto": "auto (no piensa en saludos ni charla corta)", "siempre": "siempre",
                             "nunca": "nunca (modo rápido)"}[elegido], "farol2")
        elif cmd in ("/pensamiento", "/thinking", "/razonamiento"):
            self._alternar_pensamiento(resto.lower() if resto else None)
        elif cmd == "/rapido":
            aj.pensar = not aj.pensar
            di("pensando antes de responder" if aj.pensar else "modo rápido: sin pensar", "farol2")
        elif cmd == "/aprende":
            from .habilidades import peticion_aprender
            return peticion_aprender(resto), None, True
        elif cmd == "/habilidades" and resto.lower().startswith(("importar", "instalar")):
            from . import habilidades
            origen = resto.split(" ", 1)[1].strip().strip('"') if " " in resto else ""
            if not origen:
                di("uso: /habilidades importar RUTA  (un SKILL.md, la carpeta de una habilidad o un enlace)", "mal")
                return None
            if not origen.startswith(("http://", "https://")):
                origen = str(ctx.ruta(origen))
            try:
                r = habilidades.importar(origen)
            except Exception as e:
                di(f"no he podido importarla: {e}", "mal")
                return None
            extra = f" · {len(r['archivos'])} archivo(s) de apoyo" if r["archivos"] else ""
            di(f"{'instalada' if r['nueva'] else 'actualizada'}: {r['nombre']} · {r['descripcion']}{extra}", "farol2")
        elif cmd == "/habilidades":
            from .habilidades import listar as listar_habilidades
            lista = listar_habilidades()
            if not lista:
                di("aún no ha aprendido ninguna: tras una tarea, escribe /aprende para que la guarde")
            t = Text()
            for i, h in enumerate(lista):
                t.append(("  ╰  " if i == 0 else "     ") + h["nombre"], style="farol2")
                t.append(f"  {h['descripcion']}  · usada {h['usos']} veces\n", style="tenue")
            if lista:
                t.append(f"     están en {config.HOME / 'habilidades'} (puedes editarlas a mano)", style="tenue")
                self.imprimir(t)
        elif cmd == "/deshacer":
            di(ctx.copias.deshacer(), "farol2")
        elif cmd == "/compactar":
            self._lanzar(self._compactar)
        elif cmd == "/memoria":
            config.asegurar_carpetas()
            if os.name == "nt":
                os.startfile(config.MEMORIA)
            else:
                di(leer_memoria())
        elif cmd == "/cd":
            destino = ctx.ruta(resto or str(Path.home()))
            if destino.is_dir():
                ctx.cwd = destino
                ag.mensajes.append({"role": "user", "content": f"[La carpeta de trabajo ahora es {destino}]"})
                ag.mensajes.append({"role": "assistant", "content": "Vale."})
                di(str(destino))
            else:
                di(f"no existe {destino}", "mal")
        elif cmd in ("/bien", "/mal"):
            carpeta = config.HOME / ("ejemplos_buenos" if cmd == "/bien" else "ejemplos_malos")
            carpeta.mkdir(parents=True, exist_ok=True)
            destino = carpeta / (dt.datetime.now().strftime("%Y-%m-%d_%H%M%S") + ".json")
            destino.write_text(json.dumps({"comentario": resto, "mensajes": _sin_imagenes(ag.mensajes),
                                           "herramientas": ag.herramientas}, ensure_ascii=False, indent=1, default=str),
                               encoding="utf-8")
            di(f"apuntado como {'buen' if cmd == '/bien' else 'mal'} ejemplo ({destino.name})", "farol2")
        elif cmd == "/copiar":
            try:
                import pyperclip
                pyperclip.copy(self.ultima)
                di("copiado")
            except Exception as e:
                di(str(e), "mal")
        elif cmd == "/imagen":
            partes = resto.split(" ", 1)
            ruta = ctx.ruta(partes[0]) if partes and partes[0] else None
            if not ruta or not ruta.exists():
                di("uso: /imagen RUTA texto", "mal")
                return None
            return (partes[1] if len(partes) > 1 else "Mira esta imagen."), [imagen_url(ruta)], False
        elif cmd == "/perfil":
            if self.servidor is None:
                di("el modelo no lo arrancó Duende (es un servidor externo)", "mal")
            else:
                self._lanzar(self._cambiar_perfil, resto or None)
        elif cmd in ("/modelo", "/model", "/modelos"):
            actual = config.nombre_modelo(aj.gguf)
            if not resto:
                t = Text("  ╰  ahora: duende ", style="tenue")
                t.append(actual, style="farol2")
                for nombre, desc, _ in config.modelos_elegibles():
                    t.append(f"\n     {'●' if nombre == actual else '○'} /modelo {nombre:<11}", style="farol2" if nombre == actual else "texto2")
                    t.append(desc, style="tenue")
                self.imprimir(t)
                return None
            m = config.buscar_modelo(resto)
            if not m:
                di(f"no tengo «{resto}» bajado: escribe /modelo para ver los que hay (o duende instalar --modelo …)", "mal")
            elif self.servidor is None:
                di("este modelo lo arrancó otro programa (otra terminal o un servidor externo): cámbialo allí, "
                   "o ciérralo y abre duende otra vez", "mal")
            elif m[0] == actual:
                di(f"ya estás con el duende {actual}", "tenue")
            else:
                self._lanzar(self._cambiar_modelo, m)
        elif cmd in ("/fondo", "/background", "/tareas"):
            self._cmd_fondo(resto, di)
        elif cmd == "/info":
            from .servidor import vram_usada_mb
            perf = self.servidor.perfil.nombre if self.servidor and self.servidor.perfil else "externo"
            di(f"modelo {Path(aj.gguf).name} · perfil {perf} · gráfica {vram_usada_mb()} MB (pico "
               f"{self.servidor.pico_mb if self.servidor else '?'} MB) · escribe {ag.ultima_velocidad:.1f} tok/s · lee {getattr(ag, 'ultima_lectura', 0):.0f} tok/s · "
               f"contexto {ag.tokens_usados}/{aj.contexto}")
        else:
            di(f"no conozco {cmd}: escribe /ayuda", "mal")
        return None

    def _cmd_fondo(self, resto: str, di):
        """/fondo: qué corre en segundo plano (y lo último que ha terminado). /fondo parar ID: lo para."""
        procesos = self.ctx.datos.get("procesos") or {}
        shells = self.ctx.datos.get("shells") or {}
        orden, _, ident = resto.partition(" ")
        if orden.lower() in ("parar", "stop", "kill", "matar"):
            ident = ident.strip()
            if ident in procesos:
                from .tools.terminal import matar_arbol
                if procesos[ident]["proc"].poll() is None:
                    fondo.vigilante(self.ctx).visto(ident)
                    matar_arbol(procesos[ident]["proc"].pid)
                    di(f"{ident} parado", "musgo")
                else:
                    di(f"{ident} ya había terminado")
            elif ident in shells:
                shells.pop(ident).cerrar()
                di(f"shell {ident} cerrada", "musgo")
            else:
                di(f"no hay nada con el id «{ident}»: escribe /fondo para ver la lista", "mal")
            self._fondo_cache = (0.0, [])
            return
        vivos = {p["id"]: p for p in fondo.en_marcha(self.ctx)}
        filas = []
        for pid, info in procesos.items():
            cmd = " ".join(info["cmd"].split())[:90]
            if pid in vivos:
                p = vivos[pid]
                filas.append(Text(f"  ● {pid} · en marcha · {fondo.duracion(p['segundos'])} · pid {info['proc'].pid} · {cmd}", style="musgo"))
                if p["ultima"]:
                    filas.append(Text(f"      › {p['ultima'][:150]}", style="tenue"))
                filas.append(Text(f"      salida: {info['log']}", style="tenue"))
            else:
                cod = info["proc"].returncode
                filas.append(Text(f"  ○ {pid} · terminó " + ("bien" if cod == 0 else f"con error (código {cod})") + f" · {cmd}",
                                  style="tenue" if cod == 0 else "mal"))
        for sid, s in shells.items():
            if sid in vivos:
                p = vivos[sid]
                filas.append(Text(f"  ● {sid} · shell {s.nombre} · orden en marcha {fondo.duracion(p['segundos'])} · {' '.join(p['cmd'].split())[:80]}", style="musgo"))
                if p["ultima"]:
                    filas.append(Text(f"      › {p['ultima'][:150]}", style="tenue"))
            elif s.viva():
                filas.append(Text(f"  ○ {sid} · shell {s.nombre} abierta, esperando órdenes", style="tenue"))
        if not filas:
            di("no hay nada en segundo plano")
            return
        self.imprimir(Text(f"⚙ Segundo plano: {len(vivos)} en marcha", style="farol2"), *filas,
                      Text("  ╰  /fondo parar ID para pararlo", style="tenue"))

    def _alternar_pensamiento(self, valor: str | None = None):
        if valor in ("si", "sí", "on", "ver", "1"):
            self.ver_pens = True
        elif valor in ("no", "off", "ocultar", "0"):
            self.ver_pens = False
        else:
            self.ver_pens = not self.ver_pens
        config.guardar_extra("ver_pensamiento", self.ver_pens)
        self.imprimir(Text("  ╰  " + ("verás todo lo que piensa (Ctrl+O o /pensamiento para ocultarlo)" if self.ver_pens
                                      else "pensamiento oculto: solo «Pensó N s» (Ctrl+O para verlo)"), style="farol2"))

    def _compactar(self):
        try:
            self.fase, self.extra = "cargando", "Resumiendo la conversación"
            self.agente.compactar()
            self.imprimir(Text(f"  ╰  ahora ocupa {self.agente.tokens_usados} tokens", style="tenue"))
        finally:
            self.trabajando = False
            self.invalidar()

    def _cambiar_perfil(self, perfil):
        try:
            self.fase, self.extra = "cargando", "Reiniciando el modelo"
            self.servidor.parar()
            time.sleep(1.5)
            ok = self.servidor.arrancar(perfil, esperar=lambda t: setattr(self, "extra", "Reiniciando el modelo: " + t))
            nombre = self.servidor.perfil.nombre if self.servidor.perfil else "?"
            self.imprimir(Text(f"  ╰  perfil {nombre}: {'listo' if ok else 'no arrancó'}", style="farol2" if ok else "mal"))
        finally:
            self.trabajando = False
            self.invalidar()

    def _cambiar_modelo(self, m):
        """Reinicia el servidor con otro GGUF. La conversación (self.agente.mensajes) no se toca: el nuevo
        modelo la relee entera en la primera respuesta (por eso esa tarda un poco más)."""
        nombre, _, ruta = m
        antes = self.aj.gguf
        try:
            self.fase, self.extra = "cargando", f"Cambiando al duende {nombre}"
            self.servidor.parar()
            time.sleep(1.5)
            self.aj.gguf = ruta
            ok = self.servidor.arrancar(None, esperar=lambda t: setattr(self, "extra", f"Despertando al duende {nombre}: " + t))
            if not ok:
                self.imprimir(Text(f"  ╰  el duende {nombre} no ha arrancado; vuelvo al de antes", style="mal"))
                self.aj.gguf = ruta = antes
                ok = self.servidor.arrancar(None, esperar=lambda t: setattr(self, "extra", "Volviendo al de antes: " + t))
                nombre = config.nombre_modelo(antes)
                if not ok:
                    self.imprimir(Text("  ╰  tampoco arranca el de antes (mira ~/.duende/logs/servidor.log)", style="mal"))
                    return
            else:
                config.guardar_extra("modelo_elegido", nombre)
            self.aj.contexto = self.servidor.contexto
            perfil = self.servidor.perfil.nombre if self.servidor.perfil else "?"
            self.info = f"duende {nombre} · modo {perfil} · contexto {self.aj.contexto // 1024}k"
            self.imprimir(Text(f"  ╰  ahora eres el duende {nombre} ({perfil}, {self.aj.contexto // 1024}k). La conversación "
                               "sigue: la primera respuesta tarda algo más porque la relee entera.", style="farol2"))
        finally:
            self.trabajando = False
            self.invalidar()

    def retomar(self, sm):
        """Sigue aquí una conversación guardada."""
        from .cli import leer_memoria
        guardados = getattr(sm, "_mensajes_guardados", []) or []
        self.agente.reiniciar(leer_memoria())
        self.agente.mensajes = [self.agente.mensajes[0]] + guardados[1:]
        sm.agente = self.agente
        self.grabadora.cambiar(sm)
        from .historial import _sin_markdown
        cosas = [Text(f"✦ Retomo «{sm.titulo or 'sin título'}» ({self.compartidas.hace(sm.actualizada)})",
                      style="farol2")]
        for e in [e for e in sm.eventos if e.get("tipo") in ("usuario", "fin")][-6:]:
            if e["tipo"] == "usuario":
                cosas.append(Text("> " + " ".join(e.get("texto", "").split())[:200], style="tenue"))
            elif e.get("final"):
                cosas.append(Text("● " + " ".join(_sin_markdown(e["final"]).split())[:300], style="tenue"))
        return cosas

    # ------------------------------------------------------------- arrancar
    def portada(self) -> list:
        modo = "libre (no pregunta)" if self.ctx.modo == "libre" else "con permiso para lo peligroso"
        cuerpo = Text.assemble(("✦ ", "farol"), ("Duende", "herr"), (f"  v{__version__}\n\n", "tenue"),
                               ("  /ayuda o ? ", "farol2"), ("comandos y atajos\n", "texto2"),
                               ("  Esc ", "farol2"), ("para · ", "texto2"), ("Enter ", "farol2"),
                               ("mientras trabaja le pasa lo que escribas\n\n", "texto2"),
                               ("  carpeta: ", "tenue"), (str(self.ctx.cwd) + "\n", "texto2"),
                               ("  modelo: ", "tenue"), (self.info + "\n", "texto2"),
                               ("  modo: ", "tenue"), (modo, "texto2"))
        return [Panel(cuerpo, box=box.ROUNDED, border_style="#f5a742", expand=False, padding=(0, 1))]

    def ejecutar(self):
        con = Console(theme=TEMA, highlight=False)
        for c in self.portada():
            con.print(c)
        retomada = getattr(self, "_retomar_luego", None)
        if retomada is not None:
            con.print()
            for c in self.retomar(retomada):
                con.print(c)
        con.print()
        with patch_stdout(raw=True):
            self.app.run(pre_run=lambda: self.app.create_background_task(self._bucle_pestana()))
        try:   # la pestaña como estaba: su título de antes y sin círculo de progreso
            self.app.output.write_raw("\x1b]9;4;0;0\x07")
            self.app.output.set_title(self.titulo_original or "")
            self.app.output.flush()
        except Exception:
            pass
        Console(theme=TEMA, highlight=False).print(Text("✦ Hasta luego. Para seguir con esta conversación: duende --seguir",
                                                        style="tenue"))
        # al salir: que termine lo que estuviera haciendo
        if self.trabajando and self.hilo is not None:
            self.ctx.datos["cancelar"] = True
            self.hilo.join(timeout=8)
        try:
            self.sesion.guardar()
        except Exception:
            pass
        from .tools import navegador
        navegador.cerrar(self.ctx)
        from .tools.shells import cerrar_todas
        cerrar_todas(self.ctx)


def _activar_shift_enter() -> None:
    """Shift+Enter y Ctrl+Enter = nueva línea, como en Claude Code. En Windows la consola dice si Shift o Ctrl
    estaban pulsados (Windows Terminal lo pasa en el evento de la tecla), pero prompt_toolkit trata Shift+Enter
    como un Enter normal y Ctrl+Enter como Esc + Ctrl+J (y ese Esc paraba a Duende si estaba trabajando): aquí
    los dos se convierten en Ctrl+J, que solo inserta una línea nueva. Alt+Enter sigue igual."""
    if os.name != "nt":
        return
    try:
        from prompt_toolkit.input import win32
        from prompt_toolkit.key_binding.key_processor import KeyPress
        lector = win32.ConsoleInputReader
        if getattr(lector, "_duende_shift_enter", False):
            return
        original = lector._event_to_key_presses

        def con_shift_enter(self, ev):
            estado = ev.ControlKeyState
            ctrl = self.LEFT_CTRL_PRESSED | self.RIGHT_CTRL_PRESSED
            alt = self.LEFT_ALT_PRESSED | self.RIGHT_ALT_PRESSED
            if ev.VirtualKeyCode == 0x0D and not estado & alt and estado & (self.SHIFT_PRESSED | ctrl):
                return [KeyPress(Keys.ControlJ, "\n")]
            return original(self, ev)

        lector._event_to_key_presses = con_shift_enter
        lector._duende_shift_enter = True
    except Exception:
        pass


def ejecutar(aj, cwd: Path, info: str, servidor, seguir: bool = False):
    _activar_shift_enter()
    Terminal(aj, cwd, info, servidor, seguir).ejecutar()
