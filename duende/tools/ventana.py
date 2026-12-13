"""Trabajar en UNA ventana sin estorbar al usuario.

- Captura solo la ventana objetivo (PrintWindow), aunque esté tapada por otras.
- Las coordenadas que ve el modelo son de esa captura; aquí se pasan a píxeles reales de la pantalla.
- Si hay que usar el ratón de verdad, se hace en un instante y el puntero vuelve a donde lo tenía el usuario.
"""
from __future__ import annotations

import ctypes
import sys
import time
from ctypes import wintypes

ES_WIN = sys.platform == "win32"


def _u32():
    return ctypes.windll.user32


def dpi():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass


def valida(hwnd) -> bool:
    return bool(hwnd) and bool(_u32().IsWindow(hwnd)) and bool(_u32().IsWindowVisible(hwnd))


def titulo(hwnd) -> str:
    n = _u32().GetWindowTextLengthW(hwnd)
    b = ctypes.create_unicode_buffer(n + 1)
    _u32().GetWindowTextW(hwnd, b, n + 1)
    return b.value


def es_propia(hwnd) -> bool:
    t = titulo(hwnd)
    return t == "Duende" or t.endswith(" · Duende")


class VentanaCerrada(RuntimeError):
    pass


def objetivo(ctx, estricto: bool = False) -> int:
    """La ventana en la que trabaja el agente: la que eligió (windows/screenshot) o la de delante (sin contar Duende).
    estricto: si la que tenía se ha cerrado, error (sus números y coordenadas ya no valen) en vez de cambiar de ventana."""
    h = ctx.datos.get("ventana")
    if h and valida(h):
        return h
    if h and estricto:
        ctx.datos.pop("ventana", None)
        ctx.datos.pop("marcas", None)
        raise VentanaCerrada("la ventana con la que trabajabas se ha cerrado: haz una captura (screenshot) nueva")
    from .uia import ventana_objetivo
    h = ventana_objetivo()
    ctx.datos["ventana"] = h
    return h


# Programas de Windows con nombre distinto según el idioma: el modelo pide «Bloc de notas» y la ventana dice
# «Notepad» (o al revés). Cada grupo son nombres de lo mismo.
SINONIMOS = [
    ("bloc de notas", "notepad"), ("calculadora", "calculator"), ("configuración", "configuracion", "settings"),
    ("explorador de archivos", "file explorer"), ("guardar como", "save as"),
    ("símbolo del sistema", "command prompt"), ("administrador de tareas", "task manager"),
    ("panel de control", "control panel"), ("sin título", "sin titulo", "untitled"),
]


def _variantes(parte: str) -> list[str]:
    """Lo pedido y, si no aparece tal cual, sus otras formas: los trozos de un título copiado entero («Untitled -
    Notepad» → «notepad», que sigue valiendo cuando el archivo ya tiene nombre) y el nombre en el otro idioma."""
    res = [parte]
    trozos = [x.strip() for x in parte.split(" - ") if x.strip()]
    if len(trozos) > 1:   # el último trozo suele ser el programa: primero ese
        res += [trozos[-1]] + trozos[:-1]
    for p in list(res):
        for grupo in SINONIMOS:
            if p in grupo:
                res += [g for g in grupo if g != p]
    vistos, unicas = set(), []
    for x in res:
        if x and x not in vistos:
            vistos.add(x)
            unicas.append(x)
    return unicas


def buscar(parte: str) -> int | None:
    parte = parte.lower().strip()
    ventanas = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cada(h, _):
        if _u32().IsWindowVisible(h):
            t = titulo(h)
            if t and not es_propia(h):
                ventanas.append((h, t.lower()))
        return True

    _u32().EnumWindows(cada, 0)
    for variante in _variantes(parte):
        for h, t in ventanas:
            if variante in t:
                return h
    return None


def rect(hwnd) -> tuple[int, int, int, int]:
    r = wintypes.RECT()
    # el rectángulo visible de verdad (sin la sombra invisible de Windows 10/11)
    try:
        ctypes.windll.dwmapi.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(r), ctypes.sizeof(r))
    except Exception:
        _u32().GetWindowRect(hwnd, ctypes.byref(r))
    if r.right - r.left <= 0:
        _u32().GetWindowRect(hwnd, ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


def capturar(hwnd):
    """Imagen PIL de la ventana (aunque esté detrás de otras) y su esquina en la pantalla."""
    from PIL import Image
    dpi()
    u, g = _u32(), ctypes.windll.gdi32
    if u.IsIconic(hwnd):
        u.ShowWindow(hwnd, 4)   # SW_SHOWNOACTIVATE: sin quitarle el foco al usuario
        time.sleep(0.3)
    wr = wintypes.RECT()
    u.GetWindowRect(hwnd, ctypes.byref(wr))
    ancho, alto = wr.right - wr.left, wr.bottom - wr.top
    if ancho <= 0 or alto <= 0:
        raise RuntimeError("la ventana no tiene tamaño (¿minimizada?)")
    hdc = u.GetWindowDC(hwnd)
    mem = g.CreateCompatibleDC(hdc)
    bmp = g.CreateCompatibleBitmap(hdc, ancho, alto)
    g.SelectObject(mem, bmp)
    ok = u.PrintWindow(hwnd, mem, 2)   # PW_RENDERFULLCONTENT: también Chrome, Edge y apps modernas

    class BIH(ctypes.Structure):
        _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                    ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                    ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
                    ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]

    bih = BIH(ctypes.sizeof(BIH), ancho, -alto, 1, 32, 0, 0, 0, 0, 0, 0)
    buf = ctypes.create_string_buffer(ancho * alto * 4)
    g.GetDIBits(mem, bmp, 0, alto, buf, ctypes.byref(bih), 0)
    g.DeleteObject(bmp)
    g.DeleteDC(mem)
    u.ReleaseDC(hwnd, hdc)
    if not ok:
        raise RuntimeError("PrintWindow falló")
    im = Image.frombuffer("RGB", (ancho, alto), buf, "raw", "BGRX", 0, 1)
    # recortar la sombra invisible: quedarse con el rectángulo visible
    l, t, r, b = rect(hwnd)
    caja = (max(0, l - wr.left), max(0, t - wr.top), min(ancho, r - wr.left), min(alto, b - wr.top))
    if caja[2] > caja[0] and caja[3] > caja[1]:
        im = im.crop(caja)
    return im, (wr.left + caja[0], wr.top + caja[1])


def delante(hwnd) -> None:
    """Traer la ventana al frente (solo cuando hace falta teclado o ratón de verdad)."""
    u = _u32()
    if u.GetForegroundWindow() == hwnd:
        return
    if u.IsIconic(hwnd):
        u.ShowWindow(hwnd, 9)
    u.keybd_event(0x12, 0, 0, 0)
    u.keybd_event(0x12, 0, 2, 0)
    u.SetForegroundWindow(hwnd)
    time.sleep(0.2)


def raiz_en(x: int, y: int) -> int:
    u = _u32()
    h = u.WindowFromPoint(wintypes.POINT(x, y))
    return u.GetAncestor(h, 2) if h else 0   # GA_ROOT


# --------------------------------------------------------------- ratón «de visita»
EVENTOS = {"left": (0x0002, 0x0004), "right": (0x0008, 0x0010)}


def comprobar_punto(hwnd, x: int, y: int) -> None:
    """Seguro: nunca clicar si la ventana ya no existe o si el punto cae fuera de ella."""
    if not valida(hwnd):
        raise RuntimeError("la ventana con la que trabajabas ya no existe: haz una captura (screenshot)")
    l, t, r, b = rect(hwnd)
    if not (l <= x < r and t <= y < b):
        raise RuntimeError("ese punto cae fuera de la ventana: revisa las coordenadas con una captura nueva")


def clic_y_volver(hwnd, x: int, y: int, boton: str = "left", veces: int = 1) -> None:
    """Clic en (x, y) de la pantalla y el puntero vuelve al momento a donde estaba el usuario."""
    comprobar_punto(hwnd, x, y)
    u = _u32()
    if raiz_en(x, y) != hwnd:   # tapada por otra ventana: hay que traerla delante para no clicar en la otra
        delante(hwnd)
    antes = wintypes.POINT()
    u.GetCursorPos(ctypes.byref(antes))
    abajo, arriba = EVENTOS[boton]
    try:
        u.SetCursorPos(x, y)
        for _ in range(veces):
            u.mouse_event(abajo, 0, 0, 0, 0)
            u.mouse_event(arriba, 0, 0, 0, 0)
            time.sleep(0.03)
    finally:
        time.sleep(0.02)
        u.SetCursorPos(antes.x, antes.y)


def rueda_y_volver(hwnd, x: int, y: int, cantidad: int) -> None:
    comprobar_punto(hwnd, x, y)
    u = _u32()
    if raiz_en(x, y) != hwnd:
        delante(hwnd)
    antes = wintypes.POINT()
    u.GetCursorPos(ctypes.byref(antes))
    try:
        u.SetCursorPos(x, y)
        u.mouse_event(0x0800, 0, 0, int(cantidad) * 120, 0)
    finally:
        time.sleep(0.02)
        u.SetCursorPos(antes.x, antes.y)
