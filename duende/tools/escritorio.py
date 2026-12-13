"""Control del ordenador: captura de pantalla, ratón y teclado, ventanas, portapapeles."""
from __future__ import annotations

import base64
import io
import os
import sys
import time

from .base import Contexto, Herramienta, Resultado

ANCHO_MAX = 1366  # la captura se reduce a esto para ahorrar contexto


def _dpi():
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            pass


def _sin_pantalla() -> Resultado | None:
    if sys.platform != "win32" and not os.environ.get("DISPLAY"):
        return Resultado("Error: este equipo no tiene pantalla (no se puede controlar el escritorio aquí).", error=True)
    return None


def _ventanas() -> list[dict]:
    try:
        import pygetwindow as gw
        res = []
        for w in gw.getAllWindows():
            if w.title and w.visible and w.width > 50 and w.height > 50:
                res.append({"titulo": w.title, "x": w.left, "y": w.top, "w": w.width, "h": w.height,
                            "activa": w.isActive, "min": w.isMinimized, "obj": w})
        return res
    except Exception:
        return []


def captura(ctx: Contexto, region=None, marcas: list | None = None, pantalla: bool = False) -> tuple[str, float, tuple[int, int]]:
    """Captura de la ventana objetivo (o de la pantalla entera si pantalla=True).
    Guarda en ctx.datos «origen» (esquina en la pantalla) y «escala» para convertir las coordenadas del modelo."""
    from PIL import Image
    _dpi()
    origen = (0, 0)
    if pantalla or sys.platform != "win32":
        import mss
        with mss.mss() as s:
            mon = s.monitors[1]
            img = s.grab(mon)
            im = Image.frombytes("RGB", img.size, img.bgra, "raw", "BGRX")
            origen = (mon["left"], mon["top"])
    else:
        from .ventana import capturar, objetivo
        im, origen = capturar(objetivo(ctx))
    if region:   # zoom dentro de la última captura (coordenadas de esa captura)
        x, y, w, h = region
        esc = ctx.datos.get("escala", 1.0)
        o = ctx.datos.get("origen", origen)
        caja = (int(x * esc) + o[0] - origen[0], int(y * esc) + o[1] - origen[1])
        im = im.crop((caja[0], caja[1], caja[0] + int(w * esc), caja[1] + int(h * esc)))
        buf = io.BytesIO()
        im.save(buf, format="PNG", optimize=True)
        return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode(), esc, im.size
    escala = 1.0
    if im.width > ANCHO_MAX:
        escala = im.width / ANCHO_MAX
        im = im.resize((ANCHO_MAX, round(im.height / escala)), Image.LANCZOS)
    ctx.datos["escala"], ctx.datos["origen"] = escala, origen
    if marcas:
        from .uia import marcar
        marcar(im, marcas, escala, origen)
    buf = io.BytesIO()
    im.save(buf, format="PNG", optimize=True)
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode(), escala, im.size


class Captura(Herramienta):
    nombre = "screenshot"
    descripcion = (
        "Look at the window you are working on (the front window, or the one you chose with windows(action='focus') "
        "or window='part of title'); it works even if other windows cover it. screen=true captures the whole screen. "
        "It lists the clickable elements of that window (buttons, fields, menus, links), numbered on the image: use "
        "computer(action='click', element=N) instead of guessing coordinates. Numbers are valid until the next screenshot."
    )
    parametros = {
        "type": "object",
        "properties": {
            "window": {"type": "string", "description": "Optional: part of the title of the window to work on from now on."},
            "screen": {"type": "boolean", "description": "Capture the whole screen instead of one window."},
            "region": {"type": "array", "items": {"type": "integer"},
                       "description": "Optional [x, y, width, height] to zoom into part of the last screenshot."},
        },
        "required": [],
    }

    def resumen(self, args):
        return args.get("window") or ("pantalla entera" if args.get("screen") else "")

    def ejecutar(self, args, ctx: Contexto) -> Resultado:
        if (r := _sin_pantalla()):
            return r
        region = args.get("region")
        region = region if region and len(region) == 4 else None
        pantalla = bool(args.get("screen"))
        if args.get("window") and sys.platform == "win32":
            from .ventana import buscar
            h = buscar(str(args["window"]))
            if not h:
                abiertas = "; ".join(w["titulo"][:40] for w in _ventanas()[:15])
                return Resultado(f"Error: no hay ninguna ventana con «{args['window']}». Abiertas: {abiertas}", error=True)
            ctx.datos["ventana"] = h
        marcas, titulo = [], ""
        if not region and sys.platform == "win32":
            try:
                from .uia import elementos
                from .ventana import objetivo
                titulo, marcas = elementos(hwnd=None if pantalla else objetivo(ctx))
            except Exception:
                marcas = []
            ctx.datos["marcas"] = marcas
        try:
            url, escala, tam = captura(ctx, region, marcas, pantalla)
        except Exception as e:
            if pantalla:
                return Resultado(f"Error al capturar: {e}", error=True)
            try:   # algunas ventanas no dejan capturarse solas: pantalla entera
                url, escala, tam = captura(ctx, None, marcas, True)
                pantalla = True
            except Exception as e2:
                return Resultado(f"Error al capturar: {e2}", error=True)
        if region:
            return Resultado(f"Zoom {tam[0]}x{tam[1]} de la última captura.", imagenes=[url] if ctx.vision else [])
        lineas = []
        if sys.platform == "win32" and not pantalla:
            from .ventana import objetivo, titulo as titulo_de
            lineas.append(f"Captura de la ventana «{titulo_de(objetivo(ctx))[:80]}» ({tam[0]}x{tam[1]}). "
                          "Las coordenadas x,y son de esta imagen.")
        else:
            lineas.append(f"Captura de la pantalla entera ({tam[0]}x{tam[1]}).")
        otras = [w for w in _ventanas()[:20]]
        if otras:
            lineas.append("Otras ventanas abiertas (screenshot(window=...) para trabajar en otra): " +
                          "; ".join(w["titulo"][:50] for w in otras))
        if sys.platform == "win32":
            from .uia import describir
            lineas.append(describir(titulo, marcas))
        texto = "\n\n".join(lineas)
        if not ctx.vision:
            return Resultado(texto + "\n(El modelo no tiene visión: usa los elementos numerados.)")
        return Resultado(texto, imagenes=[url])


class Ordenador(Herramienta):
    nombre = "computer"
    descripcion = (
        "Use the window you are working on without disturbing the user: clicks on numbered elements are done "
        "internally (the user's mouse does not move). Take a screenshot first. To click, use element=N with the number "
        "shown on the screenshot (exact, never guess); only if it is not numbered use x,y pixel coordinates of the "
        "screenshot. Actions: click, double_click, right_click, drag (x,y to x2,y2), scroll (amount, negative = down), "
        "type (text; with element it REPLACES what the field had, so it is also how you clear a field: text=''; "
        "append=true adds to the end instead; without element it types where the cursor is), key (keys like "
        "['enter'], ['tab'], ['esc'], ['f5']; times=N repeats it, e.g. backspace times=10), "
        "hotkey (keys like ['ctrl','s']), wait (seconds), find (text: lists the elements whose name contains it, "
        "numbered). After acting, take another screenshot to check."
    )
    parametros = {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["click", "double_click", "right_click", "move", "drag", "scroll",
                                                  "type", "key", "hotkey", "wait", "find"]},
            "element": {"type": "integer", "description": "Number of a clickable element from the last screenshot or find."},
            "x": {"type": "integer"}, "y": {"type": "integer"},
            "x2": {"type": "integer"}, "y2": {"type": "integer"},
            "text": {"type": "string", "description": "Text to type (for type) or to find."},
            "keys": {"type": "array", "items": {"type": "string"}, "description": "Keys for key/hotkey."},
            "amount": {"type": "integer", "description": "Scroll clicks or seconds to wait."},
            "append": {"type": "boolean", "description": "For type with element: add to the end instead of replacing."},
            "times": {"type": "integer", "description": "For key: how many times to press it (max 50)."},
        },
        "required": ["action"],
    }

    def resumen(self, args):
        a = args.get("action", "")
        if args.get("element") is not None and a in ("click", "double_click", "right_click", "move", "type", "scroll"):
            return f"{a} [{args.get('element')}]" + (f" «{str(args.get('text', ''))[:40]}»" if a == "type" else "")
        if a in ("click", "double_click", "right_click", "move"):
            return f"{a} ({args.get('x')},{args.get('y')})"
        if a == "type":
            return f"escribir «{str(args.get('text', ''))[:40]}»"
        if a in ("key", "hotkey"):
            return f"{a} {'+'.join(args.get('keys') or [])}"
        if a == "find":
            return f"buscar «{args.get('text', '')}»"
        return a

    def ejecutar(self, args, ctx: Contexto) -> Resultado:
        if (r := _sin_pantalla()):
            return r
        _dpi()
        a = args.get("action")
        if sys.platform != "win32":
            return Resultado("Error: el control del escritorio solo está disponible en Windows.", error=True)
        from . import ventana as V
        from . import uia
        try:
            hwnd = V.objetivo(ctx, estricto=a not in ("find", "wait"))
        except V.VentanaCerrada as e:
            return Resultado(f"Error: {e}.", error=True)
        marcas = ctx.datos.get("marcas") or []
        esc = ctx.datos.get("escala", 1.0)
        origen = ctx.datos.get("origen", V.rect(hwnd)[:2])

        if a == "find":
            try:
                titulo, lista = uia.elementos(maximo=40, texto=str(args.get("text") or ""), hwnd=hwnd)
            except Exception as e:
                return Resultado(f"Error leyendo la ventana: {e}", error=True)
            ctx.datos["marcas"] = lista
            if not lista:
                return Resultado(f"En «{titulo[:70]}» no hay ningún elemento pulsable que contenga «{args.get('text', '')}».")
            return Resultado(uia.describir(titulo, lista))
        if a == "wait":
            time.sleep(min(30, int(args.get("amount") or 1)))
            return Resultado("Hecho: esperar.")

        marca = None
        if args.get("element") is not None:
            n = int(args["element"])
            if not 1 <= n <= len(marcas):
                return Resultado(f"Error: no hay elemento {n}. Haz una captura (screenshot) o usa find para tener números al día.", error=True)
            marca = marcas[n - 1]

        def punto(kx="x", ky="y"):
            if marca is not None and kx == "x":
                return marca["centro"]
            if args.get(kx) is None or args.get(ky) is None:
                raise ValueError(f"faltan {kx},{ky} (o element)")
            return int(args[kx] * esc) + origen[0], int(args[ky] * esc) + origen[1]

        como = ""
        try:
            if a in ("click", "double_click", "right_click"):
                hecho = None
                if marca is not None and a != "right_click":
                    hecho = uia.pulsar(hwnd, marca, doble=(a == "double_click"))
                if hecho:
                    como = f" ({hecho} sin mover tu ratón)"
                else:
                    x, y = punto()
                    V.clic_y_volver(hwnd, x, y, "right" if a == "right_click" else "left", 2 if a == "double_click" else 1)
                    como = " (con el ratón un instante; ha vuelto a su sitio)"
            elif a == "move":
                return Resultado("No muevo tu ratón: para pasar por encima de algo no hace falta; haz clic o captura.")
            elif a == "scroll":
                x, y = punto() if (marca is not None or args.get("x") is not None) else (
                    lambda r: ((r[0] + r[2]) // 2, (r[1] + r[3]) // 2))(V.rect(hwnd))
                V.rueda_y_volver(hwnd, x, y, int(args.get("amount") or -5))
            elif a == "drag":
                import pyautogui
                pyautogui.FAILSAFE = True
                x1, y1 = punto()
                x2, y2 = punto("x2", "y2")
                V.delante(hwnd)
                antes = pyautogui.position()
                pyautogui.moveTo(x1, y1)
                pyautogui.dragTo(x2, y2, duration=0.3, button="left")
                pyautogui.moveTo(*antes)
                como = " (con el ratón; ha vuelto a su sitio)"
            elif a == "type":
                texto = str(args.get("text") or "")
                anadir = bool(args.get("append"))
                queda = uia.escribir(hwnd, marca, texto, anadir) if marca is not None else None
                if queda is not None:
                    q = queda if len(queda) <= 80 else queda[:77] + "…"
                    como = f" (sin usar el teclado; el campo dice ahora «{q}»)" if queda else " (el campo ha quedado vacío)"
                else:
                    import pyautogui
                    if marca is not None:   # con el teclado: primero el cursor en ese campo
                        if not uia.enfocar(hwnd, marca):
                            hecho = uia.pulsar(hwnd, marca)
                            if not hecho:
                                V.clic_y_volver(hwnd, *marca["centro"])
                    V.delante(hwnd)
                    if marca is not None and not anadir:   # sustituir: seleccionar lo que hubiera
                        pyautogui.hotkey("ctrl", "a")
                        if not texto:
                            pyautogui.press("delete")
                    self._teclear(texto)
                    como = _comprobar_tecleo(texto)
            elif a == "key":
                import pyautogui
                V.delante(hwnd)
                veces = max(1, min(50, int(args.get("times") or 1)))
                teclas = args.get("keys") or [args.get("text") or "enter"]
                for _ in range(veces):
                    for k in teclas:
                        pyautogui.press(str(k).lower())
                if veces > 1:
                    como = f" ×{veces}"
            elif a == "hotkey":
                import pyautogui
                V.delante(hwnd)
                pyautogui.hotkey(*[k.lower() for k in (args.get("keys") or [])])
            else:
                return Resultado(f"Error: acción desconocida {a}", error=True)
        except Exception as e:
            if e.__class__.__name__ == "FailSafeException":
                return Resultado("Detenido: el usuario movió el ratón a la esquina (freno de emergencia).", error=True)
            return Resultado(f"Error: {e}", error=True)
        time.sleep(0.3)
        return Resultado(f"Hecho: {self.resumen(args)}{como}. Haz una captura para comprobar el resultado.")

    @staticmethod
    def _teclear(texto: str):
        """Teclea el texto tal cual. Va carácter a carácter como Unicode (SendInput), no simulando Shift + letra:
        así no se pierden mayúsculas (pasaba en el Bloc de notas nuevo: «Hola desde duende») y salen acentos, ñ y
        emojis sin tocar el portapapeles. Saltos de línea y tabuladores van como las teclas Enter y Tab."""
        if not texto:
            return
        if sys.platform == "win32" and _teclear_unicode(texto):
            return
        import pyautogui
        if texto.isascii():
            pyautogui.typewrite(texto, interval=0.01)
        else:  # acentos y ñ: pegar desde el portapapeles
            import pyperclip
            viejo = pyperclip.paste()
            pyperclip.copy(texto)
            pyautogui.hotkey("ctrl", "v")
            time.sleep(0.2)
            pyperclip.copy(viejo)


def _comprobar_tecleo(texto: str) -> str:
    """Tras teclear, lee el campo con el foco y mira que el texto está tal cual. Algunos programas lo cambian
    (el autocorrector del Bloc de notas en inglés «corrige» palabras en español y, si van deprisa, deja basura):
    mejor que el modelo se entere aquí que no al final."""
    if sys.platform != "win32" or not texto.strip():
        return ""
    time.sleep(0.4)
    try:
        from .uia import texto_enfocado
        hay = texto_enfocado()
    except Exception:
        return ""
    if hay is None:
        return ""
    limpio = lambda s: "".join(s.replace("\r", "").replace("\n", "").split())   # noqa: E731
    if limpio(texto) in limpio(hay):
        return " (comprobado: el texto está tal cual)"
    cola = " ".join(hay.replace("\r", "\n").split("\n")[-3:]).strip()
    cola = cola if len(cola) <= 160 else "…" + cola[-159:]
    return (f". OJO: el programa NO se ha quedado con el texto exacto; ahora pone «{cola}». Puede ser su "
            "autocorrector: si es un campo numerado, usa type con element (lo pone tal cual, sin teclado); si no, "
            "corrígelo y vuelve a mirar")


PASO_TECLEO, PAUSA_TECLEO = 2, 0.012   # eventos por envío (pulsar + soltar = 1 carácter) y pausa entre envíos


def _teclear_unicode(texto: str) -> bool:
    """SendInput con KEYEVENTF_UNICODE. False si Windows no se lo ha tragado entero (entonces se usa pyautogui)."""
    import ctypes
    from ctypes import wintypes

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

    class _U(ctypes.Union):   # del tamaño de MOUSEINPUT, el mayor de la unión de INPUT
        _fields_ = [("ki", KEYBDINPUT), ("_relleno", ctypes.c_byte * 32)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("u", _U)]

    UNICODE, ARRIBA, TECLADO = 0x0004, 0x0002, 1
    texto = texto.replace("\r\n", "\n").replace("\r", "\n")
    eventos = []
    for ch in texto:
        if ch in "\n\t":   # Enter y Tab como teclas: en Unicode algunos campos no los entienden
            vk = 0x0D if ch == "\n" else 0x09
            eventos += [(vk, 0, 0), (vk, 0, ARRIBA)]
            continue
        b = ch.encode("utf-16-le")
        for i in range(0, len(b), 2):   # fuera del plano básico (emojis): dos mitades
            unidad = int.from_bytes(b[i:i + 2], "little")
            eventos += [(0, unidad, UNICODE), (0, unidad, UNICODE | ARRIBA)]
    enviar = ctypes.windll.user32.SendInput
    enviar.argtypes = [wintypes.UINT, ctypes.c_void_p, ctypes.c_int]
    for i in range(0, len(eventos), PASO_TECLEO):   # a trozos, con una pausa: que el programa no pierda letras
        trozo = eventos[i:i + PASO_TECLEO]
        arr = (INPUT * len(trozo))()
        for j, (vk, scan, flags) in enumerate(trozo):
            arr[j].type = TECLADO
            arr[j].u.ki = KEYBDINPUT(vk, scan, flags, 0, 0)
        if enviar(len(trozo), ctypes.byref(arr), ctypes.sizeof(INPUT)) != len(trozo):
            return i != 0   # bloqueado desde el principio: que lo intente pyautogui; a medias: no repetir lo ya escrito
        time.sleep(PAUSA_TECLEO)
    return True


class Ventanas(Herramienta):
    nombre = "windows"
    descripcion = (
        "Manage windows and apps. Actions: list, focus/minimize/maximize/close (by part of the title), "
        "open (a program, file, folder or URL with its default app, e.g. 'notepad', 'C:/x.pdf', 'https://...'). "
        "open + admin=true opens a program elevated (the user accepts a Windows UAC window). NOTE: you cannot type or "
        "click into an elevated window (Windows blocks it), so to RUN admin commands use run_command(admin=true), "
        "not an admin terminal window. Open an admin window only when the user wants it for themselves."
    )
    parametros = {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["list", "focus", "minimize", "maximize", "close", "open"]},
            "title": {"type": "string", "description": "Part of the window title."},
            "target": {"type": "string", "description": "What to open (for open)."},
            "admin": {"type": "boolean", "description": "For open: open it as administrator (UAC window)."},
        },
        "required": ["action"],
    }

    def peligro(self, args, ctx):
        return "cierra una ventana (puede perder trabajo sin guardar)" if args.get("action") == "close" else None

    def _abrir_admin(self, destino: str, ctx: Contexto) -> Resultado:
        if sys.platform != "win32":
            return Resultado("Error: admin=true solo funciona en Windows.", error=True)
        import ctypes
        partes = destino.strip().split(" ", 1)
        exe, params = partes[0], (partes[1] if len(partes) > 1 else None)
        h = ctypes.windll.user32.GetForegroundWindow()
        r = ctypes.windll.shell32.ShellExecuteW(h, "runas", os.path.expandvars(exe), params, str(ctx.cwd), 1)
        if r <= 32:
            if r == 5:   # SE_ERR_ACCESSDENIED: pulsó «No» en la ventana de Windows
                return Resultado("El usuario NO ha dado permiso de administrador (pulsó «No»). No lo repitas.", error=True)
            return Resultado(f"Error: Windows no pudo abrir {destino} como administrador (código {r}).", error=True)
        return Resultado(f"Abierto {destino} como administrador (el usuario aceptó la ventana de Windows). Ojo: no puedes "
                         "escribir ni pulsar en una ventana de administrador; para ejecutar comandos con permisos usa "
                         "run_command(admin=true).")

    def ejecutar(self, args, ctx: Contexto) -> Resultado:
        a = args.get("action")
        if a == "open":
            destino = args.get("target") or args.get("title") or ""
            if not destino:
                return Resultado("Error: falta target.", error=True)
            if args.get("admin"):
                return self._abrir_admin(destino, ctx)
            try:
                if sys.platform == "win32":
                    if os.path.exists(os.path.expandvars(destino)) or destino.startswith(("http://", "https://")):
                        os.startfile(os.path.expandvars(destino))
                    else:
                        import subprocess
                        subprocess.Popen(["cmd", "/c", "start", "", destino], creationflags=0x08000000)
                else:
                    import subprocess
                    subprocess.Popen(["xdg-open", destino])
            except Exception as e:
                return Resultado(f"Error abriendo {destino}: {e}", error=True)
            time.sleep(1.5)
            if sys.platform == "win32":   # lo recién abierto suele quedar delante: trabajar en esa ventana
                from .ventana import es_propia
                import ctypes
                h = ctypes.windll.user32.GetForegroundWindow()
                if h and not es_propia(h):
                    ctx.datos["ventana"] = h
                    ctx.datos.pop("marcas", None)
            return Resultado(f"Abierto {destino}. Haz una captura (screenshot) para verlo.")
        if (r := _sin_pantalla()):
            return r
        vs = _ventanas()
        if a == "list":
            if not vs:
                return Resultado("No se pudieron listar ventanas.")
            return Resultado("\n".join(f"- {w['titulo']}" + (" (activa)" if w["activa"] else "") + (" (minimizada)" if w["min"] else "") for w in vs))
        titulo = (args.get("title") or "").lower()
        candidatas = [w for w in vs if titulo and titulo in w["titulo"].lower()]
        if not candidatas:
            return Resultado(f"Error: no hay ventana con «{args.get('title')}». Abiertas: " + "; ".join(w["titulo"][:40] for w in vs[:15]), error=True)
        w = candidatas[0]["obj"]
        if a in ("focus", "maximize"):
            ctx.datos["ventana"] = getattr(w, "_hWnd", None)   # a partir de ahora trabaja en esta
            ctx.datos.pop("marcas", None)
        try:
            if a == "focus":
                if w.isMinimized:
                    w.restore()
                w.activate()
            elif a == "minimize":
                w.minimize()
            elif a == "maximize":
                w.maximize()
            elif a == "close":
                w.close()
        except Exception as e:
            # activate() falla a veces en Windows aunque funcione; comprobamos
            if a != "focus":
                return Resultado(f"Error: {e}", error=True)
        return Resultado(f"Hecho: {a} «{candidatas[0]['titulo']}».")


class Portapapeles(Herramienta):
    nombre = "clipboard"
    descripcion = "Read or set the clipboard text."
    parametros = {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["get", "set"]},
            "text": {"type": "string", "description": "Text to copy (for set)."},
        },
        "required": ["action"],
    }

    def ejecutar(self, args, ctx: Contexto) -> Resultado:
        try:
            import pyperclip
            if args.get("action") == "set":
                pyperclip.copy(args.get("text", ""))
                return Resultado("Copiado al portapapeles.")
            t = pyperclip.paste()
            return Resultado(t if t else "(portapapeles vacío)")
        except Exception as e:
            return Resultado(f"Error con el portapapeles: {e}", error=True)


HERRAMIENTAS = [Captura(), Ordenador(), Ventanas(), Portapapeles()]
