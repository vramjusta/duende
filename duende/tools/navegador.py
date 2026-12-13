"""Navegador propio (Playwright + Chrome) con perfil separado en ~/.duende/navegador.

Cada elemento con el que se puede interactuar recibe un número [n]; el modelo usa ese número.
"""
from __future__ import annotations

import base64
import queue
import threading

from .base import Contexto, Herramienta, Resultado, recortar
from .. import config

JS_ELEMENTOS = r"""
() => {
  const sel = 'a[href], button, input, textarea, select, [role=button], [role=link], [role=checkbox], [role=tab], [role=menuitem], [role=option], [contenteditable=true], summary, label[for]';
  const vis = el => { const r = el.getBoundingClientRect(); const s = getComputedStyle(el);
    return r.width > 1 && r.height > 1 && s.visibility !== 'hidden' && s.display !== 'none' && r.bottom > 0 && r.top < innerHeight * 3; };
  document.querySelectorAll('[data-duende]').forEach(e => e.removeAttribute('data-duende'));
  const out = []; let n = 0;
  for (const el of document.querySelectorAll(sel)) {
    if (!vis(el)) continue;
    n++; el.setAttribute('data-duende', n);
    const tag = el.tagName.toLowerCase();
    const tipo = el.getAttribute('type') || el.getAttribute('role') || '';
    let txt = (el.getAttribute('aria-label') || el.innerText || el.value || el.getAttribute('placeholder') || el.getAttribute('title') || el.getAttribute('name') || '').trim().replace(/\s+/g, ' ').slice(0, 80);
    let extra = '';
    if (tag === 'a') extra = ' -> ' + (el.getAttribute('href') || '').slice(0, 80);
    if (tag === 'input' && ['checkbox','radio'].includes(tipo)) extra = el.checked ? ' [marcado]' : ' [sin marcar]';
    if ((tag === 'input' || tag === 'textarea') && el.value && !['checkbox','radio','submit','button'].includes(tipo)) extra = ' = "' + String(el.value).slice(0, 40) + '"';
    if (tag === 'select') extra = ' = "' + (el.options[el.selectedIndex]?.text || '') + '" opciones: ' + [...el.options].slice(0, 12).map(o => o.text.trim()).join(' | ');
    out.push(`[${n}] ${tag}${tipo ? ':' + tipo : ''} "${txt}"${extra}`);
    if (n >= 250) break;
  }
  return out.join('\n');
}
"""


class Navegador(Herramienta):
    nombre = "browser"
    descripcion = (
        "Control a real Chrome window (its own profile, logins are kept). Use it for sites that need JavaScript, "
        "logins, forms or clicking. Actions: goto (url), read (page text + numbered interactive elements), "
        "click (ref), type (ref, text, submit), select (ref, value), check (ref), press (key), scroll (amount), "
        "back, screenshot, tabs, switch_tab (index), close. Refs are the [n] numbers from the last read."
    )
    parametros = {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["goto", "read", "click", "type", "select", "check", "press",
                                                  "scroll", "back", "screenshot", "tabs", "switch_tab", "close"]},
            "url": {"type": "string"},
            "ref": {"type": "integer", "description": "Element number [n] from read."},
            "text": {"type": "string", "description": "Text to type, key to press, or option to select."},
            "submit": {"type": "boolean", "description": "Press Enter after typing."},
            "amount": {"type": "integer", "description": "Scroll amount in screens (negative = up) or tab index."},
        },
        "required": ["action"],
    }

    def resumen(self, args):
        a = args.get("action", "")
        if a == "goto":
            return f"ir a {args.get('url', '')}"
        if a in ("click", "check"):
            return f"{a} [{args.get('ref')}]"
        if a == "type":
            return f"escribir en [{args.get('ref')}] «{str(args.get('text', ''))[:40]}»"
        return a

    def _pagina(self, ctx: Contexto):
        est = ctx.datos.get("navegador")
        if est and est.get("ctx"):
            try:
                pag = est["pagina"]
                if pag.is_closed():
                    pag = est["ctx"].pages[-1] if est["ctx"].pages else est["ctx"].new_page()
                    est["pagina"] = pag
                return pag
            except Exception:
                ctx.datos.pop("navegador", None)
        from playwright.sync_api import sync_playwright
        pw = sync_playwright().start()
        carpeta = config.HOME / "navegador"
        carpeta.mkdir(parents=True, exist_ok=True)
        opciones = dict(headless=bool(ctx.datos.get("navegador_oculto")), viewport={"width": 1280, "height": 860},
                        locale="es-ES", args=["--disable-blink-features=AutomationControlled"])
        try:
            bctx = pw.chromium.launch_persistent_context(str(carpeta), channel="chrome", **opciones)
        except Exception:
            bctx = pw.chromium.launch_persistent_context(str(carpeta), **opciones)
        pag = bctx.pages[0] if bctx.pages else bctx.new_page()
        ctx.datos["navegador"] = {"pw": pw, "ctx": bctx, "pagina": pag}
        return pag

    def _leer(self, pag) -> str:
        try:
            pag.wait_for_load_state("domcontentloaded", timeout=10000)
        except Exception:
            pass
        elementos = pag.evaluate(JS_ELEMENTOS)
        texto = pag.evaluate("() => document.body ? document.body.innerText : ''")
        return (f"Página: {pag.title()}\nURL: {pag.url}\n\n--- texto ---\n{recortar(texto, 12000)}\n\n"
                f"--- elementos ---\n{elementos or '(ninguno)'}")

    def _el(self, pag, ref):
        if ref is None:
            raise ValueError("falta ref (haz read primero)")
        loc = pag.locator(f'[data-duende="{int(ref)}"]')
        if loc.count() == 0:
            raise ValueError(f"no existe [{ref}]; la página cambió, haz read otra vez")
        return loc.first

    def ejecutar(self, args, ctx: Contexto) -> Resultado:
        # Playwright (API síncrona) deja un bucle de asyncio en el hilo donde arranca: si fuera el hilo principal,
        # la siguiente entrada de prompt_toolkit fallaría ("asyncio.run() cannot be called from a running event
        # loop"). Además sus objetos solo valen en el hilo que los creó. Por eso todo va a un hilo propio.
        try:
            return hilo().llamar(lambda: self._ejecutar(args, ctx))
        except TimeoutError:
            return Resultado("Error: el navegador no responde (más de 3 min). Prueba otra vez o usa web_fetch.", error=True)

    def _ejecutar(self, args, ctx: Contexto) -> Resultado:
        a = args.get("action")
        if a == "close":
            est = ctx.datos.pop("navegador", None)
            if est:
                try:
                    est["ctx"].close()
                    est["pw"].stop()
                except Exception:
                    pass
            return Resultado("Navegador cerrado.")
        try:
            pag = self._pagina(ctx)
        except Exception as e:
            return Resultado(f"Error abriendo el navegador: {e}. (¿Falta 'playwright install chromium'?)", error=True)
        try:
            if a == "goto":
                url = args.get("url", "")
                if not url.startswith(("http://", "https://", "file:")):
                    url = "https://" + url
                pag.goto(url, wait_until="domcontentloaded", timeout=45000)
                pag.wait_for_timeout(800)
                return Resultado(self._leer(pag))
            if a == "read":
                return Resultado(self._leer(pag))
            if a == "click":
                el = self._el(pag, args.get("ref"))
                try:
                    el.click(timeout=4000)
                except Exception:
                    el.click(timeout=3000, force=True)   # algo lo tapaba (cookies, un aviso): clic directo
                pag.wait_for_timeout(900)
                return Resultado("Clic hecho.\n\n" + self._leer(pag))
            if a == "type":
                el = self._el(pag, args.get("ref"))
                el.fill(args.get("text", ""), timeout=10000)
                if args.get("submit"):
                    el.press("Enter")
                    pag.wait_for_timeout(1200)
                    return Resultado("Escrito y enviado.\n\n" + self._leer(pag))
                return Resultado(f"Escrito en [{args.get('ref')}].")
            if a == "select":
                el = self._el(pag, args.get("ref"))
                try:
                    el.select_option(label=args.get("text", ""), timeout=5000)
                except Exception:
                    el.select_option(value=args.get("text", ""), timeout=5000)
                return Resultado(f"Seleccionado «{args.get('text')}».")
            if a == "check":
                el = self._el(pag, args.get("ref"))
                el.click(timeout=5000)
                return Resultado(f"Cambiado [{args.get('ref')}].")
            if a == "press":
                pag.keyboard.press(args.get("text") or "Enter")
                pag.wait_for_timeout(600)
                return Resultado(f"Tecla {args.get('text') or 'Enter'} pulsada.")
            if a == "scroll":
                pag.mouse.wheel(0, int(args.get("amount") or 1) * 800)
                pag.wait_for_timeout(500)
                return Resultado(self._leer(pag))
            if a == "back":
                pag.go_back(timeout=20000)
                return Resultado(self._leer(pag))
            if a == "screenshot":
                png = pag.screenshot(type="png")
                url = "data:image/png;base64," + base64.b64encode(png).decode()
                return Resultado(f"Captura de {pag.url}", imagenes=[url] if ctx.vision else [])
            if a == "tabs":
                est = ctx.datos["navegador"]
                return Resultado("\n".join(f"{i}: {p.title()} — {p.url}" for i, p in enumerate(est["ctx"].pages)))
            if a == "switch_tab":
                est = ctx.datos["navegador"]
                est["pagina"] = est["ctx"].pages[int(args.get("amount") or 0)]
                est["pagina"].bring_to_front()
                return Resultado(self._leer(est["pagina"]))
        except Exception as e:
            return Resultado(f"Error en el navegador ({a}): {str(e).splitlines()[0][:300]}", error=True)
        return Resultado(f"Error: acción desconocida {a}", error=True)


class _Hilo:
    """Un único hilo para todo lo del navegador."""
    def __init__(self):
        self.cola: queue.Queue = queue.Queue()
        threading.Thread(target=self._bucle, daemon=True, name="duende-navegador").start()

    def _bucle(self):
        while True:
            funcion, caja = self.cola.get()
            try:
                caja["valor"] = funcion()
            except BaseException as e:  # se devuelve al que llamó
                caja["error"] = e
            caja["listo"].set()

    def llamar(self, funcion, espera: float = 180):
        caja = {"listo": threading.Event()}
        self.cola.put((funcion, caja))
        if not caja["listo"].wait(espera):
            raise TimeoutError("navegador")
        if "error" in caja:
            raise caja["error"]
        return caja.get("valor")


_hilo: _Hilo | None = None
_candado = threading.Lock()


def hilo() -> _Hilo:
    global _hilo
    with _candado:
        if _hilo is None:
            _hilo = _Hilo()
        return _hilo


def cerrar(ctx: Contexto) -> None:
    """Cierra el navegador (si se abrió) desde su propio hilo."""
    if not ctx.datos.get("navegador"):
        return
    try:
        hilo().llamar(lambda: Navegador()._ejecutar({"action": "close"}, ctx), espera=20)
    except Exception:
        pass


HERRAMIENTAS = [Navegador()]
