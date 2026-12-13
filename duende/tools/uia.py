"""Qué se puede pulsar en pantalla, preguntándoselo a Windows (UI Automation) en vez de adivinarlo en la captura.

Windows sabe dónde está cada botón, campo de texto, menú o enlace de la ventana (también dentro de Chrome y Edge).
Se numeran, se pintan los números sobre la captura y el modelo dice «pulsa el 12»: el clic va al centro exacto.
"""
from __future__ import annotations

import sys
import time

TIPOS = {
    50000: "botón", 50002: "casilla", 50003: "desplegable", 50004: "campo de texto", 50005: "enlace",
    50007: "elemento", 50011: "menú", 50013: "opción", 50015: "deslizador", 50019: "pestaña",
    50024: "elemento", 50031: "botón", 50029: "fila", 50035: "columna", 50030: "documento",
}
P_NOMBRE, P_TIPO, P_RECT, P_FUERA, P_ACTIVO, P_VALOR = 30005, 30003, 30001, 30022, 30010, 30045
TREE_DESCENDIENTES = 4

_uia = None


def _cliente():
    global _uia
    import comtypes
    import comtypes.client
    try:
        comtypes.CoInitialize()   # cada hilo del agente necesita COM iniciado
    except OSError:
        pass
    if _uia is None:
        comtypes.client.GetModule("UIAutomationCore.dll")
        from comtypes.gen.UIAutomationClient import CUIAutomation, IUIAutomation
        _uia = comtypes.client.CreateObject(CUIAutomation, interface=IUIAutomation)
    return _uia


def _titulo(hwnd) -> str:
    import ctypes
    n = ctypes.windll.user32.GetWindowTextLengthW(hwnd)
    b = ctypes.create_unicode_buffer(n + 1)
    ctypes.windll.user32.GetWindowTextW(hwnd, b, n + 1)
    return b.value


def ventana_objetivo() -> int:
    """La ventana de delante, saltándose la propia app de Duende (si el usuario la está usando para dar la orden)."""
    import ctypes
    u = ctypes.windll.user32
    h = u.GetForegroundWindow()
    for _ in range(40):
        if not h:
            break
        t = _titulo(h)
        propia = t == "Duende" or t.endswith(" · Duende")
        if u.IsWindowVisible(h) and t and not propia and not u.IsIconic(h):
            return h
        h = u.GetWindow(h, 2)   # GW_HWNDNEXT: la siguiente por debajo
    return u.GetForegroundWindow()


def elementos(maximo: int = 70, texto: str | None = None, hwnd: int | None = None,
              con_objetos: bool = False) -> tuple[str, list[dict]]:
    """(título de la ventana, [{tipo, nombre, rect=(l,t,r,b), centro=(x,y)}]) en píxeles reales de la pantalla."""
    if sys.platform != "win32":
        return "", []
    import ctypes
    uia = _cliente()
    hwnd = hwnd or ventana_objetivo()
    raiz = uia.ElementFromHandle(hwnd)
    tipos = [uia.CreatePropertyCondition(P_TIPO, t) for t in TIPOS]
    cond = uia.CreateAndCondition(uia.CreateOrConditionFromArray(tipos), uia.CreatePropertyCondition(P_FUERA, False))
    cache = uia.CreateCacheRequest()
    for p in (P_NOMBRE, P_TIPO, P_RECT, P_ACTIVO):
        cache.AddProperty(p)
    t0 = time.time()
    arr = raiz.FindAllBuildCache(TREE_DESCENDIENTES, cond, cache)
    ancho = ctypes.windll.user32.GetSystemMetrics(0)
    alto = ctypes.windll.user32.GetSystemMetrics(1)
    vistos, res = set(), []
    for i in range(arr.Length):
        e = arr.GetElement(i)
        try:
            r = e.CachedBoundingRectangle
            l, t, rr, b = r.left, r.top, r.right, r.bottom
            nombre = (e.CachedName or "").strip().replace("\n", " ")
            tipo = TIPOS.get(e.CachedControlType, "elemento")
            activo = bool(e.CachedIsEnabled)
        except Exception:
            continue
        if rr - l < 4 or b - t < 4 or rr < 0 or b < 0 or l > ancho or t > alto or not activo:
            continue
        if not nombre and tipo not in ("campo de texto", "documento", "casilla", "desplegable"):
            continue
        clave = (l, t, rr, b)
        if clave in vistos:
            continue
        vistos.add(clave)
        if texto and texto.lower() not in nombre.lower():
            continue
        d = {"tipo": tipo, "nombre": nombre[:80], "rect": clave, "centro": ((l + rr) // 2, (t + b) // 2)}
        if con_objetos:
            d["obj"] = e
        res.append(d)
        if len(res) >= maximo or time.time() - t0 > 4:
            break
    return _titulo(hwnd), res


def marcar(imagen, lista: list[dict], escala: float, origen: tuple[int, int] = (0, 0)):
    """Pinta un recuadro y su número sobre cada elemento (la captura está reducida por «escala»)."""
    from PIL import ImageDraw, ImageFont
    d = ImageDraw.Draw(imagen)
    try:
        fuente = ImageFont.truetype(r"C:\Windows\Fonts\segoeuib.ttf", 13)
    except OSError:
        fuente = ImageFont.load_default()
    for n, e in enumerate(lista, 1):
        ox, oy = origen
        l, t, r, b = (int((v - (ox if i % 2 == 0 else oy)) / escala) for i, v in enumerate(e["rect"]))
        d.rectangle((l, t, r, b), outline=(245, 167, 66), width=1)
        etiqueta = str(n)
        caja = d.textbbox((0, 0), etiqueta, font=fuente)
        w, h = caja[2] - caja[0] + 6, caja[3] - caja[1] + 4
        x, y = max(0, l - 1), max(0, t - h) if t - h >= 0 else t
        d.rectangle((x, y, x + w, y + h), fill=(245, 167, 66))
        d.text((x + 3, y + 1 - caja[1]), etiqueta, fill=(26, 18, 8), font=fuente)
    return imagen


def describir(titulo: str, lista: list[dict]) -> str:
    if not lista:
        return f"Ventana «{titulo[:70]}»: Windows no informa de elementos pulsables (usa coordenadas de la captura)."
    filas = [f"[{n}] {e['tipo']} «{e['nombre']}»" if e["nombre"] else f"[{n}] {e['tipo']}" for n, e in enumerate(lista, 1)]
    return (f"Elementos pulsables de «{titulo[:70]}» (numerados también en la imagen). Para pulsar uno: "
            f"computer(action='click', element=N). No calcules coordenadas si está en la lista:\n" + "\n".join(filas))


# ----------------------------------------------------------------- actuar sin ratón
PAT_INVOKE, PAT_VALUE, PAT_EXPAND, PAT_SELITEM, PAT_TOGGLE, PAT_LEGACY = 10000, 10002, 10005, 10010, 10015, 10018
PAT_TEXT = 10014


def texto_enfocado(maximo: int = 200_000) -> str | None:
    """El texto del campo o documento que tiene el foco del teclado (para comprobar qué ha quedado escrito).
    None si el programa no lo cuenta (juegos, terminales, algunos campos web)."""
    from comtypes.gen import UIAutomationClient as U
    try:
        e = _cliente().GetFocusedElement()
    except Exception:
        return None
    p = _patron(e, PAT_VALUE, U.IUIAutomationValuePattern)
    if p:
        try:
            v = p.CurrentValue
            if v is not None:
                return v[-maximo:]
        except Exception:
            pass
    p = _patron(e, PAT_TEXT, U.IUIAutomationTextPattern)
    if p:
        try:
            return p.DocumentRange.GetText(maximo)
        except Exception:
            pass
    return None


def _patron(e, pid, interfaz):
    try:
        p = e.GetCurrentPattern(pid)
        return p.QueryInterface(interfaz) if p else None
    except Exception:
        return None


def localizar(hwnd: int, marca: dict):
    """Vuelve a encontrar el elemento marcado (mismo tipo y nombre, el más cercano a donde estaba)."""
    _, lista = elementos(maximo=400, hwnd=hwnd, con_objetos=True)
    cx, cy = marca["centro"]
    candidatos = [e for e in lista if e["tipo"] == marca["tipo"] and e["nombre"] == marca["nombre"]] or lista
    if not candidatos:
        return None
    mejor = min(candidatos, key=lambda e: (e["centro"][0] - cx) ** 2 + (e["centro"][1] - cy) ** 2)
    if (mejor["centro"][0] - cx) ** 2 + (mejor["centro"][1] - cy) ** 2 > 60 ** 2 and mejor["nombre"] != marca["nombre"]:
        return None
    return mejor


def pulsar(hwnd: int, marca: dict, doble: bool = False) -> str | None:
    """Pulsa el elemento por dentro (como un lector de pantalla): sin mover el ratón ni quitar el foco.
    Devuelve cómo lo hizo, o None si el programa no lo permite (entonces se usa el ratón)."""
    from comtypes.gen import UIAutomationClient as U
    m = localizar(hwnd, marca)
    if not m:
        return None
    e = m["obj"]
    if m["tipo"] in ("campo de texto", "documento") and not doble:   # pulsar un campo = dejarlo listo para escribir
        try:
            e.SetFocus()
            return "con el cursor en el campo"
        except Exception:
            pass
    if doble:
        p = _patron(e, PAT_LEGACY, U.IUIAutomationLegacyIAccessiblePattern)
        if p:
            try:
                p.DoDefaultAction()
                return "acción por defecto"
            except Exception:
                return None
        return None
    for pid, interfaz, metodo, como in (
            (PAT_INVOKE, U.IUIAutomationInvokePattern, "Invoke", "pulsado"),
            (PAT_TOGGLE, U.IUIAutomationTogglePattern, "Toggle", "marcado/desmarcado"),
            (PAT_SELITEM, U.IUIAutomationSelectionItemPattern, "Select", "seleccionado"),
            (PAT_EXPAND, U.IUIAutomationExpandCollapsePattern, None, "abierto/cerrado"),
            (PAT_LEGACY, U.IUIAutomationLegacyIAccessiblePattern, "DoDefaultAction", "acción por defecto")):
        p = _patron(e, pid, interfaz)
        if not p:
            continue
        try:
            if metodo is None:   # desplegables y menús: abrir si está cerrado, cerrar si está abierto
                (p.Collapse if p.CurrentExpandCollapseState == 1 else p.Expand)()
            else:
                getattr(p, metodo)()
            return como
        except Exception:
            continue
    return None


def enfocar(hwnd: int, marca: dict) -> bool:
    """Pone el foco del teclado en el elemento (lo que hace un clic en un campo), sin mover el ratón."""
    m = localizar(hwnd, marca)
    if not m:
        return False
    try:
        m["obj"].SetFocus()
        return True
    except Exception:
        return False


def escribir(hwnd: int, marca: dict, texto: str, anadir: bool = False) -> str | None:
    """Escribe en un campo sin teclado. Por defecto SUSTITUYE lo que tuviera (como seleccionar todo y escribir);
    con anadir=True lo pone al final. Devuelve lo que dice el campo después, o None si el campo no lo admite
    o no se ha quedado con el texto (entonces se usa el teclado)."""
    from comtypes.gen import UIAutomationClient as U
    m = localizar(hwnd, marca)
    if not m:
        return None
    p = _patron(m["obj"], PAT_VALUE, U.IUIAutomationValuePattern)
    if not p:
        return None
    try:
        if p.CurrentIsReadOnly:
            return None
        nuevo = (p.CurrentValue or "") + texto if anadir else texto
        try:
            m["obj"].SetFocus()   # que Enter, Tab o un atajo después vayan a este campo
        except Exception:
            pass
        p.SetValue(nuevo)
        despues = p.CurrentValue or ""
        if despues.replace("\r\n", "\n") != nuevo.replace("\r\n", "\n"):
            return None
        return despues
    except Exception:
        return None
