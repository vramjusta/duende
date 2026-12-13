"""Internet: buscar (DuckDuckGo, sin cuenta) y leer páginas como texto."""
from __future__ import annotations

import os
import re

from .base import Contexto, Herramienta, Resultado, recortar

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0 Safari/537.36"


class BuscarWeb(Herramienta):
    nombre = "web_search"
    descripcion = (
        "Search the internet. Returns titles, URLs and snippets. Use it for anything current (versions, prices, news, "
        "dates, people) or anything you are not sure about. Do not put a year in the query unless the user asked for one. "
        "Snippets can be outdated: open the best result with web_fetch before answering. "
        "images=true searches pictures and returns direct image URLs (then show one with show_image)."
    )
    parametros = {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "Search query."},
            "max_results": {"type": "integer", "description": "1-15, default 8."},
            "news": {"type": "boolean", "description": "Search recent news instead of the web."},
            "images": {"type": "boolean", "description": "Search images: returns direct image URLs."},
        },
        "required": ["query"],
    }

    def ejecutar(self, args, ctx: Contexto) -> Resultado:
        # En el entrenamiento se usa un buscador simulado (DUENDE_BUSCADOR_FALSO=url)
        falso = ctx.datos.get("web_falsa") or os.environ.get("DUENDE_BUSCADOR_FALSO")
        n = max(1, min(15, int(args.get("max_results") or 8)))
        if falso:
            return self._falso(falso, args["query"], n)
        try:
            from ddgs import DDGS
        except ImportError:
            return Resultado("Error: falta el paquete ddgs.", error=True)
        res, fallo = [], None
        # motores fiables primero: el de Wikipedia de ddgs falla a veces con DNS y hacía perder ~14 s por búsqueda
        motores = ["duckduckgo,brave,bing,mojeek", "auto", "auto"]
        for intento in range(3):
            try:
                with DDGS(timeout=8) as d:
                    if args.get("images"):
                        res = list(d.images(args["query"], max_results=n, region="es-es"))
                    elif args.get("news"):
                        res = list(d.news(args["query"], max_results=n, region="es-es"))
                    else:
                        res = list(d.text(args["query"], max_results=n, region="es-es" if intento < 2 else "wt-wt",
                                          backend=motores[intento]))
                fallo = None
                if res:
                    break
            except Exception as e:
                fallo = e
                import time
                time.sleep(0.5)
        if fallo is not None:
            return Resultado(f"Error buscando: {str(fallo)[:200]}. Prueba otra consulta o abre directamente la web oficial con web_fetch.", error=True)
        if not res:
            return Resultado("Sin resultados. Prueba con otras palabras.")
        filas = []
        if args.get("images"):
            for i, r in enumerate(res, 1):
                filas.append(f"{i}. {r.get('title', '')[:120]}\n   imagen: {r.get('image', '')}\n   página: {r.get('url', '')}")
            return Resultado("\n".join(filas) + "\n\n(Para enseñársela al usuario: show_image con la URL de «imagen».)")
        for i, r in enumerate(res, 1):
            url = r.get("href") or r.get("url") or ""
            fecha = f" ({r['date'][:10]})" if r.get("date") else ""
            filas.append(f"{i}. {r.get('title', '')}{fecha}\n   {url}\n   {r.get('body', '')[:300]}")
        return Resultado("\n".join(filas) + AVISO)

    def _falso(self, base, query, n):
        import httpx
        try:
            r = httpx.get(base.rstrip("/") + "/buscar", params={"q": query, "n": n}, timeout=20)
            return Resultado(r.text + (AVISO if not r.text.startswith("Sin resultados") else ""))
        except Exception as e:
            return Resultado(f"Error buscando: {e}", error=True)


AVISO = ("\n\n(Los fragmentos pueden estar desfasados o ser de otra cosa parecida. Para versiones, precios, horarios "
         "o datos concretos abre la fuente oficial con web_fetch antes de responder.)")


class LeerWeb(Herramienta):
    nombre = "web_fetch"
    descripcion = (
        "Download a web page and return its main text as markdown (no ads or menus). Also works for raw files, "
        "JSON APIs and PDFs on the web. Use start to continue reading a long page."
    )
    parametros = {
        "type": "object",
        "properties": {
            "url": {"type": "string", "description": "Full URL (https://...)."},
            "start": {"type": "integer", "description": "Character offset to continue a long page. Default 0."},
        },
        "required": ["url"],
    }

    def ejecutar(self, args, ctx: Contexto) -> Resultado:
        import httpx
        url = args["url"].strip()
        if not re.match(r"https?://", url):
            url = "https://" + url
        falso = ctx.datos.get("web_falsa")
        if falso:  # entrenamiento: internet simulado
            try:
                r = httpx.get(falso.rstrip("/") + "/pagina", params={"url": url}, timeout=20)
            except Exception as e:
                return Resultado(f"Error descargando {url}: {e}", error=True)
            if r.status_code == 404:
                return Resultado(f"Error HTTP 404 en {url}. Prueba otra fuente.", error=True)
            texto = self._html(r.text, url)
            ini = max(0, int(args.get("start") or 0))
            return Resultado(f"URL: {url}\n\n{texto[ini: ini + 20000]}")
        try:
            with httpx.Client(follow_redirects=True, timeout=30, headers={"User-Agent": UA, "Accept-Language": "es-ES,es;q=0.9,en;q=0.8"}) as c:
                r = c.get(url)
        except Exception as e:
            return Resultado(f"Error descargando {url}: {e}", error=True)
        if r.status_code >= 400:
            return Resultado(f"Error HTTP {r.status_code} en {url}. Prueba otra fuente.", error=True)
        tipo = r.headers.get("content-type", "")
        if "pdf" in tipo:
            texto = self._pdf(r.content)
        elif "html" in tipo or r.text.lstrip()[:15].lower().startswith(("<!doctype", "<html")):
            texto = self._html(r.text, str(r.url))
        else:
            texto = r.text
        if not texto.strip():
            return Resultado(f"La página {r.url} no tiene texto legible (puede necesitar JavaScript; usa la herramienta browser).", error=True)
        if "html" in tipo and not int(args.get("start") or 0):
            imgs = imagenes_de_pagina(r.text, str(r.url))
            if imgs:
                texto += "\n\n## Imágenes de la página\n" + "\n".join(f"- {u}" for u in imgs)
        ini = max(0, int(args.get("start") or 0))
        trozo = texto[ini: ini + 20000]
        pie = ""
        if ini + 20000 < len(texto):
            pie = f"\n\n[Página de {len(texto)} caracteres. Sigue con start={ini + 20000}.]"
        return Resultado(f"URL: {r.url}\n\n{trozo}{pie}")

    @staticmethod
    def _html(html: str, url: str) -> str:
        try:
            import trafilatura
            t = trafilatura.extract(html, url=url, output_format="markdown", include_links=True,
                                    include_tables=True, favor_recall=True)
            if t and len(t) > 200:
                titulo = re.search(r"<title[^>]*>(.*?)</title>", html, re.I | re.S)
                return (f"# {titulo.group(1).strip()}\n\n" if titulo else "") + t
        except Exception:
            pass
        html = re.sub(r"(?is)<(script|style|noscript|svg).*?</\1>", " ", html)
        texto = re.sub(r"(?s)<[^>]+>", " ", html)
        texto = re.sub(r"&nbsp;", " ", texto)
        return re.sub(r"\s{3,}", "\n\n", texto).strip()

    @staticmethod
    def _pdf(datos: bytes) -> str:
        try:
            import io
            from pypdf import PdfReader
            r = PdfReader(io.BytesIO(datos))
            return "\n".join((p.extract_text() or "") for p in r.pages[:60])
        except Exception as e:
            return f"(no se pudo leer el PDF: {e})"


def imagenes_de_pagina(html: str, base: str, maximo: int = 8) -> list[str]:
    """La imagen principal (og:image) y las primeras imágenes grandes de una página, con URL absoluta."""
    from urllib.parse import urljoin
    vistas: list[str] = []
    for m in re.finditer(r'<meta[^>]+(?:property|name)=["\'](?:og:image|twitter:image)["\'][^>]*>', html, re.I):
        c = re.search(r'content=["\']([^"\']+)', m.group(0), re.I)
        if c:
            vistas.append(urljoin(base, c.group(1).strip()))
    for m in re.finditer(r'<img\b[^>]*>', html, re.I):
        etiqueta = m.group(0)
        src = re.search(r'(?:data-src|src)=["\']([^"\']+)', etiqueta, re.I)
        if not src or src.group(1).startswith("data:"):
            continue
        url = urljoin(base, src.group(1).strip())
        if re.search(r"(logo|icon|sprite|avatar|pixel|blank|spacer)|\.svg($|\?)", url, re.I):
            continue
        ancho = re.search(r'width=["\']?(\d+)', etiqueta)
        if ancho and int(ancho.group(1)) < 120:
            continue
        vistas.append(url)
    salida = []
    for u in vistas:
        if u not in salida and u.startswith("http"):
            salida.append(u)
    return salida[:maximo]


FIRMAS_IMAGEN = (b"\x89PNG", b"\xff\xd8\xff", b"RIFF", b"GIF8", b"BM")


class MostrarImagen(Herramienta):
    nombre = "show_image"
    descripcion = (
        "Show the user a picture right here in the chat (and look at it yourself). Give a direct image URL "
        "(from web_search with images=true, or from the '## Imágenes de la página' list of web_fetch) or a local file "
        "path. Use it whenever the user asks to see a photo, a picture, a logo, a chart or an image file. "
        "Much better than opening a browser and taking screenshots."
    )
    parametros = {
        "type": "object",
        "properties": {
            "source": {"type": "string", "description": "Image URL (https://...) or local file path."},
            "caption": {"type": "string", "description": "Optional short caption."},
        },
        "required": ["source"],
    }

    def resumen(self, args):
        return args.get("caption") or args.get("source", "")

    def ejecutar(self, args, ctx: Contexto) -> Resultado:
        import base64
        import hashlib
        import io
        fuente = str(args.get("source", "")).strip().strip('"')
        if re.match(r"https?://", fuente):
            import httpx
            try:
                with httpx.Client(follow_redirects=True, timeout=20, headers={"User-Agent": UA}) as c:
                    r = c.get(fuente)
            except Exception as e:
                return Resultado(f"Error descargando la imagen: {e}", error=True)
            if r.status_code >= 400:
                return Resultado(f"Error HTTP {r.status_code} con esa imagen. Prueba otra URL.", error=True)
            if not r.headers.get("content-type", "").startswith("image/") and not r.content.startswith(FIRMAS_IMAGEN):
                return Resultado("Esa URL no es una imagen (es una página). Usa la URL directa de la imagen.", error=True)
            datos = r.content
        else:
            ruta = ctx.ruta(fuente)
            if not ruta.is_file():
                return Resultado(f"No existe el archivo {ruta}.", error=True)
            datos = ruta.read_bytes()
        if len(datos) > 25 * 1024 * 1024:
            return Resultado("La imagen pesa demasiado (más de 25 MB).", error=True)
        try:
            from PIL import Image
            im = Image.open(io.BytesIO(datos))
            im.load()
            ancho, alto = im.size
            im = im.convert("RGB")
            if max(im.size) > 1600:
                im.thumbnail((1600, 1600))
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=88)
            jpg = buf.getvalue()
        except Exception as e:
            return Resultado(f"No he podido abrir la imagen: {e}", error=True)
        # copia local para que el usuario la pueda abrir o guardar
        from .. import config
        carpeta = config.HOME / "imagenes"
        carpeta.mkdir(parents=True, exist_ok=True)
        destino = carpeta / (hashlib.sha1(datos).hexdigest()[:12] + ".jpg")
        destino.write_bytes(jpg)
        url = "data:image/jpeg;base64," + base64.b64encode(jpg).decode()
        return Resultado(f"Imagen mostrada al usuario ({ancho}x{alto}). Copia en {destino}.", imagenes=[url],
                         vista={"mostrar": str(destino), "pie": args.get("caption", "")})


HERRAMIENTAS = [BuscarWeb(), LeerWeb(), MostrarImagen()]

