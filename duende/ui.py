"""Pantalla de Duende: farolillo animado, pensamiento en vivo, tarjetas de herramientas y diffs."""
from __future__ import annotations

import random
import sys
import threading
import time

from rich.console import Console, Group
from rich.live import Live
from rich.markdown import Markdown
from rich.padding import Padding
from rich.panel import Panel
from rich.text import Text
from rich.theme import Theme

from .agente import Oyente
from .llm import Respuesta
from .tools.base import Resultado

# Paleta: luz de farolillo sobre fondo cálido.
TEMA = Theme({
    "farol": "bold #f5a742",
    "farol2": "#ffbf66",
    "musgo": "#93bd78",
    "musgo2": "#5f7f4c",
    "tenue": "#857d72",
    "texto2": "#b3aa9d",
    "piensa": "italic #8f877b",
    "herr": "bold #eee8de",
    "ok": "#93bd78",
    "mal": "bold #ec8471",
    "aviso": "#f5a742",
    "mas": "#9fcb84",
    "menos": "#ef8f7d",
    "palo": "#3d3832",
})

VERBOS = ["cavilando", "trasteando", "rebuscando", "hurgando", "maquinando", "rumiando", "enredando",
          "husmeando", "cuchicheando con los bits", "removiendo el caldero", "atando cabos", "repasando el mapa"]
FAROL = ["✦", "✧", "✶", "✷", "✸", "✷", "✶", "✧"]

ICONOS = {
    "read_file": ("¶", "Leyendo"), "write_file": ("+", "Escribiendo"), "edit_file": ("✎", "Editando"),
    "list_dir": ("▤", "Mirando carpeta"), "find_files": ("⌕", "Buscando archivos"), "grep": ("⌕", "Buscando texto"),
    "run_command": ("❯", "Ejecutando"), "process": ("⚙", "Proceso"),
    "web_search": ("◍", "Buscando en internet"), "web_fetch": ("◍", "Leyendo web"),
    "screenshot": ("▣", "Mirando la pantalla"), "computer": ("↖", "Ratón y teclado"), "windows": ("▭", "Ventanas"),
    "clipboard": ("⎘", "Portapapeles"), "browser": ("◎", "Navegador"),
    "todo": ("☰", "Tareas"), "schedule": ("◷", "Programando"), "ask_user": ("?", "Pregunta"), "memory": ("✱", "Memoria"),
}

LOGO = [
    [("  ", ""), ("{f}", "farol"), ("{t}", "herr")],
]


def resumen_resultado(nombre: str, texto: str) -> str:
    """Una línea útil por herramienta (en vez de la primera línea del resultado)."""
    lineas = [l for l in texto.strip().splitlines() if l.strip()]
    if nombre == "read_file":
        n = sum(1 for l in lineas if l[:7].strip().isdigit())
        return f"{n} líneas leídas" if n else (lineas[0][:120] if lineas else "")
    if nombre == "list_dir":
        return f"{max(0, len(lineas) - 1)} elementos"
    if nombre == "find_files":
        return lineas[0] if lineas and lineas[0].startswith("No hay") else f"{len(lineas)} archivos"
    if nombre == "grep":
        if lineas and lineas[0].startswith("Sin coincidencias"):
            return "sin coincidencias"
        return f"{len(lineas)} coincidencias"
    if nombre == "web_search":
        import re as _re
        n = sum(1 for l in lineas if _re.match(r"\d+\. ", l))
        return f"{n} resultados" if n else (lineas[0][:120] if lineas else "")
    if nombre == "web_fetch":
        titulo = next((l[2:] for l in lineas if l.startswith("# ")), "")
        return (titulo[:100] or "página leída") + f"  ({len(texto) // 1000}k caracteres)"
    if nombre == "recall":
        if lineas and lineas[0].startswith("No encuentro"):
            return "nada en conversaciones anteriores"
        n = sum(1 for l in lineas if l.startswith("["))
        return f"{n} conversación" + ("es" if n != 1 else "") + " anterior" + ("es" if n != 1 else "")
    if nombre == "skill":
        return lineas[0][:120] if lineas and not lineas[0].startswith("#") else (lineas[1][:120] if len(lineas) > 1 else "")
    return ""


class UI(Oyente):
    def __init__(self):
        self.c = Console(theme=TEMA, highlight=False, soft_wrap=False)
        self.live: Live | None = None
        self.t0 = 0.0
        self.pens = ""
        self.txt = ""
        self.fase = "espera"          # pensando | escribiendo | herramienta
        self.verbo = random.choice(VERBOS)
        self.herr_prep = ""
        self.tokens_vivos = 0
        self._lock = threading.Lock()
        self.borrador_nota = ""       # lo que escribes mientras trabaja (lo pone el lector de teclado)
        self._ocultar_nota = False    # al cerrar un texto que se queda en pantalla, sin la línea de la nota

    # ------------------------------------------------------------- portada
    def portada(self, version: str, info: str, animar: bool = True):
        frames = 10 if animar and sys.stdout.isatty() else 1
        with Live(console=self.c, refresh_per_second=20, transient=True) as lv:
            for i in range(frames):
                lv.update(self._logo(FAROL[i % len(FAROL)], letras=int(len("duende") * (i + 1) / frames)))
                time.sleep(0.07)
        self.c.print(self._logo("✦", letras=6))
        self.c.print()
        self.c.print(Text.assemble(("  v", "tenue"), (version, "tenue"), ("  ·  ", "tenue"), (info, "tenue")))
        self.c.print(Text("  /ayuda comandos · Esc parar · Alt+Enter nueva línea · !comando terminal directa", style="tenue"))
        self.c.print()

    def _logo(self, farol: str, letras: int):
        lineas = []
        for fila in LOGO:
            t = Text()
            for trozo, estilo in fila:
                if trozo == "{f}":
                    trozo = farol
                elif trozo == "{t}":
                    trozo = "  " + "duende"[:letras]
                t.append(trozo, style=estilo)
            lineas.append(t)
        return Group(*lineas)

    # ---------------------------------------------------------- en directo
    def _entrada(self):
        """La línea de escribir, abajo del todo mientras trabaja: como la pregunta normal (✦ y cursor), para que se
        vea que puedes escribirle. Lo que escribas se le pasa con Enter sin pararlo."""
        if self._ocultar_nota:
            return None
        cursor = "▌" if int(time.time() * 2) % 2 == 0 else " "    # parpadea (rich esconde el cursor de verdad)
        linea = Text("✦ ", style="farol")
        if self.borrador_nota:
            ancho = max(20, self.c.width - 34)
            visible = self.borrador_nota if len(self.borrador_nota) <= ancho else "…" + self.borrador_nota[-(ancho - 1):]
            linea.append(visible, style="herr")
            linea.append(cursor, style="farol")
            linea.append("   Enter: se lo paso sin pararlo", style="tenue")
        else:
            linea.append(cursor, style="farol")
            linea.append("escribe aquí para decirle algo sin pararlo · Esc para parar", style="tenue")
        return Group(Text(""), linea)

    def _vista(self):
        dur = time.time() - self.t0
        f = FAROL[int(dur * 8) % len(FAROL)]
        if self.fase == "escribiendo":
            md = Padding(Markdown(self.txt or " "), (0, 0, 0, 2))
            entrada = self._entrada()
            return Group(md, entrada) if entrada is not None else md
        linea = Text()
        linea.append(f"  {f} ", style="farol")
        if self.fase == "herramienta":
            ic, nom = ICONOS.get(self.herr_prep, ("⚒", self.herr_prep))
            linea.append(f"{nom}…", style="farol2")
        else:
            linea.append(f"{self.verbo}…", style="farol2")
        linea.append(f"  {dur:.0f}s", style="tenue")
        if self.tokens_vivos:
            linea.append(f" · {self.tokens_vivos} tok", style="tenue")
        partes = [linea]
        if self.pens.strip():
            ultima = self.pens.strip().splitlines()[-1][-110:]
            partes.append(Text("    " + ultima, style="piensa"))
        entrada = self._entrada()
        if entrada is not None:
            partes.append(entrada)
        return Group(*partes)

    def _empezar_live(self):
        if self.live is None:
            self.live = Live(self._vista(), console=self.c, refresh_per_second=12, transient=True,
                             get_renderable=self._vista)
            self.live.start()

    def _parar_live(self):
        if self.live is not None:
            try:
                if not self.live.transient:   # el texto se queda en pantalla: sin la línea de la nota
                    self._ocultar_nota = True
                    self.live.refresh()
                self.live.stop()
            except Exception:
                pass
            finally:
                self._ocultar_nota = False
            self.live = None

    # ------------------------------------------------------ notas a mitad
    def nota_enviada(self, texto: str):
        self.c.print(Text.assemble(("  → ", "farol"), (texto, "texto2"), ("   la leerá en el siguiente paso", "tenue")))

    def notas_leidas(self, ids):
        n = len(list(ids))
        self.c.print(Text("  ✓ ha leído tu nota" if n == 1 else f"  ✓ ha leído tus {n} notas", style="musgo"))

    def aviso_fondo(self, avisos):
        from . import fondo
        self._parar_live()
        for a in avisos:
            self.c.print(Text("  ⚙ en segundo plano: " + fondo.resumen(a), style="aviso" if fondo.es_malo(a) else "musgo"))

    # ----------------------------------------------------------- Oyente
    def inicio_paso(self, n):
        self.t0 = time.time()
        self.pens, self.txt, self.fase, self.tokens_vivos = "", "", "pensando", 0
        self.pens_mostrado = False
        self.verbo = random.choice(VERBOS)
        self._empezar_live()

    def pensamiento(self, trozo):
        self.pens += trozo
        self.tokens_vivos += 1

    def texto(self, trozo):
        if self.fase != "escribiendo":
            # al empezar a escribir, el pensamiento se cierra en una línea
            if not trozo.strip() and not self.txt:
                return
            self._cerrar_pensamiento()
            self.fase = "escribiendo"
            self._parar_live()
            self.live = Live(console=self.c, refresh_per_second=10, transient=False, get_renderable=self._vista,
                             vertical_overflow="visible")
            self.live.start()
        self.txt += trozo
        self.tokens_vivos += 1

    def preparando_herramienta(self, nombre):
        if self.fase == "pensando":
            self._cerrar_pensamiento()
        if self.fase == "escribiendo":
            self._parar_live()
        self._empezar_live()
        self.fase, self.herr_prep = "herramienta", nombre

    def _cerrar_pensamiento(self):
        if self.pens.strip() and not self.pens_mostrado:
            self.pens_mostrado = True
            self._parar_live()
            dur = time.time() - self.t0
            if dur >= 1.5:
                self.c.print(Text(f"  › pensó {dur:.0f} s", style="tenue"))
            if self.fase == "pensando":
                self._empezar_live()

    def fin_respuesta(self, r: Respuesta):
        self._cerrar_pensamiento()
        self._parar_live()
        if self.fase == "escribiendo" and r.contenido.strip():
            self.c.print()

    def corto(self, s: str) -> str:
        cwd = getattr(self, "cwd", None)
        if cwd:
            base = str(cwd).rstrip("\\/")
            s = s.replace(base + "\\", "").replace(base + "/", "")
        return s

    def herramienta_inicio(self, nombre, args, resumen):
        self._parar_live()
        ic, nom = ICONOS.get(nombre, ("⚒", nombre))
        t = Text()
        t.append(f"  {ic} ", style="farol")
        t.append(nom, style="herr")
        if resumen:
            t.append("  " + self.corto(resumen).replace("\n", " ⏎ ")[:150], style="texto2")
        self.c.print(t)
        if nombre == "run_command" and args.get("admin"):
            self.c.print(Text("    Windows te va a pedir permiso de administrador: mira la ventana que sale y dale a «Sí» "
                              "(o «No» si no quieres)", style="aviso"))
        self.t0 = time.time()
        self.fase = "herramienta"
        self.herr_prep = nombre
        # mientras la herramienta trabaja (un comando largo, la ventana de administrador...) sigue viéndose el
        # estado y lo que escribas
        self._empezar_live()

    def herramienta_fin(self, nombre, args, res: Resultado, segundos):
        estilo = "mal" if res.error else "tenue"
        primera = res.texto.strip().splitlines()[0] if res.texto.strip() else ""
        vista = res.vista or {}
        if res.error:
            self.c.print(Text(f"    ╰ {self.corto(primera)[:200]}", style=estilo))
            return
        resumen = resumen_resultado(nombre, res.texto)
        if resumen:
            self.c.print(Text(f"    ╰ {resumen}" + (f"  {segundos:.1f}s" if segundos >= 1 else ""), style="tenue"))
            return
        if "diff" in vista and vista["diff"]:
            self.c.print(Text(f"    ╰ +{vista['mas']} −{vista['menos']}", style="tenue"))
            self._diff(vista["diff"])
        elif "todo" in vista:
            for i in vista["todo"]:
                m = {"done": ("✔", "ok"), "in_progress": ("➜", "farol"), "pending": ("○", "tenue")}.get(i.get("status"), ("○", "tenue"))
                self.c.print(Text.assemble(("    " + m[0] + " ", m[1]), (i["text"], "tenue" if i.get("status") == "done" else "")))
        elif nombre == "run_command":
            lineas = [l for l in res.texto.strip().splitlines() if l.strip()]
            for l in lineas[-7:-1] if len(lineas) > 1 else []:
                self.c.print(Text("    │ " + l[:160], style="tenue"))
            self.c.print(Text(f"    ╰ {lineas[-1] if lineas else ''}", style="tenue"))
        else:
            n = res.texto.count("\n") + 1
            extra = f"  ({n} líneas)" if n > 2 else ""
            self.c.print(Text(f"    ╰ {primera[:140]}{extra}  {segundos:.1f}s", style="tenue"))

    def _diff(self, d: str):
        lineas = [l for l in d.splitlines() if not l.startswith(("---", "+++"))]
        for l in lineas[:24]:
            if l.startswith("+"):
                self.c.print(Text("    " + l[:170], style="mas"))
            elif l.startswith("-"):
                self.c.print(Text("    " + l[:170], style="menos"))
            elif l.startswith("@@"):
                self.c.print(Text("    " + l[:80], style="musgo2"))
            else:
                self.c.print(Text("    " + l[:170], style="tenue"))
        if len(lineas) > 24:
            self.c.print(Text(f"    … {len(lineas) - 24} líneas más", style="tenue"))

    def aviso(self, texto):
        self._parar_live()
        self.c.print(Text("  ! " + texto, style="aviso"))

    def compactando(self):
        self._parar_live()
        self.c.print(Text("  ⟲ el contexto está casi lleno: resumo lo anterior para seguir…", style="aviso"))

    # ------------------------------------------------------- interacción
    def confirmar(self, titulo: str, detalle: str) -> bool:
        self._parar_live()
        from rich import box
        self.c.print(Panel(Group(Text(titulo, style="tenue"), Text(detalle[:800])),
                           title=Text(" ¿Le dejas hacer esto? ", style="farol"), title_align="left",
                           border_style="#f5a742", box=box.ROUNDED, padding=(0, 1), expand=False))
        while True:
            r = self.c.input("  [farol]›[/] [tenue]s = permitir · n = no · t = permitir todo en esta sesión[/] ").strip().lower()
            if r in ("s", "si", "sí", "y", ""):
                return True
            if r in ("n", "no"):
                return False
            if r == "t":
                self.modo_libre_pedido = True
                return True

    def preguntar(self, pregunta: str, opciones: list[str]) -> str:
        self._parar_live()
        self.c.print(Text("  ? " + pregunta, style="farol"))
        for i, o in enumerate(opciones, 1):
            self.c.print(Text(f"    {i}. {o}", style="farol2"))
        r = self.c.input("  [farol]›[/] ").strip()
        if r.isdigit() and 1 <= int(r) <= len(opciones):
            return opciones[int(r) - 1]
        return r

    def estado(self, tokens: int, contexto: int, velocidad: float, modo: str, pensar: bool):
        pct = 100 * tokens / contexto if contexto else 0
        barra_n = int(pct / 10)
        barra = "▰" * barra_n + "▱" * (10 - barra_n)
        t = Text("  ")
        t.append(barra, style="musgo" if pct < 60 else ("aviso" if pct < 80 else "mal"))
        t.append(f" {tokens / 1000:.1f}k/{contexto // 1000}k", style="tenue")
        if velocidad:
            t.append(f" · {velocidad:.0f} tok/s", style="tenue")
        t.append(f" · {modo}", style="tenue")
        if not pensar:
            t.append(" · rápido", style="tenue")
        self.c.print(t)
