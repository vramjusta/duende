"""Habilidades: procedimientos que el duende aprende y reutiliza («así se exportan mis facturas»).

Cada habilidad es una carpeta ~/.duende/habilidades/<nombre>/SKILL.md con el formato abierto de Agent Skills
(cabecera con name y description, y debajo los pasos), así que también se pueden copiar de otros agentes.
El prompt solo lleva la lista (nombre + una línea); el cuerpo lo lee el modelo con skill(action='use') cuando
la petición encaja. Los usos se apuntan aparte (uso.json) para no tocar el archivo que el usuario puede editar.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import time
import unicodedata
from pathlib import Path

from . import config

CARPETA = config.HOME / "habilidades"
USOS = CARPETA / "uso.json"
MAX_CUERPO = 20000


def slug(nombre: str) -> str:
    t = unicodedata.normalize("NFKD", (nombre or "").lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = re.sub(r"[^a-z0-9]+", "-", t).strip("-")
    return t[:60].strip("-")


def _partir(texto: str) -> tuple[dict, str]:
    """Separa la cabecera YAML sencilla (clave: valor) del cuerpo."""
    meta: dict = {}
    cuerpo = texto
    if texto.startswith("---"):
        fin = texto.find("\n---", 3)
        if fin != -1:
            for linea in texto[3:fin].splitlines():
                if ":" in linea and not linea.startswith((" ", "\t")):
                    k, v = linea.split(":", 1)
                    meta[k.strip()] = v.strip().strip('"').strip("'")
            cuerpo = texto[fin + 4:].lstrip("\n")
    return meta, cuerpo


def _usos() -> dict:
    try:
        return json.loads(USOS.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _guardar_usos(d: dict) -> None:
    CARPETA.mkdir(parents=True, exist_ok=True)
    USOS.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")


def _archivo(nombre: str) -> Path:
    return CARPETA / slug(nombre) / "SKILL.md"


def listar() -> list[dict]:
    if not CARPETA.exists():
        return []
    usos = _usos()
    res = []
    for f in sorted(CARPETA.glob("*/SKILL.md")):
        if f.parent.name.startswith("."):   # .anteriores, .importando-…
            continue
        try:
            meta, cuerpo = _partir(f.read_text(encoding="utf-8"))
        except OSError:
            continue
        s = f.parent.name
        u = usos.get(s, {})
        res.append({"nombre": s, "titulo": meta.get("name") or s, "descripcion": meta.get("description", ""),
                    "usos": int(u.get("usos", 0)), "ultimo": u.get("ultimo"), "creada": u.get("creada") or f.stat().st_ctime,
                    "actualizada": f.stat().st_mtime, "origen": u.get("origen", "usuario"), "lineas": cuerpo.count("\n") + 1,
                    "ruta": str(f)})
    res.sort(key=lambda x: (-(x["ultimo"] or 0), x["nombre"]))
    return res


def leer(nombre: str) -> dict | None:
    f = _archivo(nombre)
    if not f.is_file():
        # por si el modelo da el título en vez del nombre de carpeta
        for h in listar():
            if h["titulo"].lower() == (nombre or "").lower():
                f = Path(h["ruta"])
                break
        else:
            return None
    meta, cuerpo = _partir(f.read_text(encoding="utf-8"))
    return {"nombre": f.parent.name, "titulo": meta.get("name") or f.parent.name, "descripcion": meta.get("description", ""),
            "cuerpo": cuerpo, "ruta": str(f), "texto": f.read_text(encoding="utf-8")}


def guardar(nombre: str, descripcion: str, cuerpo: str, origen: str = "duende") -> dict:
    s = slug(nombre)
    if not s:
        raise ValueError("falta un nombre para la habilidad")
    descripcion = " ".join((descripcion or "").split())[:300]
    if not descripcion:
        raise ValueError("falta la descripción (una línea: cuándo se usa)")
    cuerpo = (cuerpo or "").strip()
    if not cuerpo:
        raise ValueError("faltan las instrucciones")
    if len(cuerpo) > MAX_CUERPO:
        raise ValueError(f"las instrucciones son demasiado largas ({len(cuerpo)} caracteres, máximo {MAX_CUERPO})")
    f = CARPETA / s / "SKILL.md"
    f.parent.mkdir(parents=True, exist_ok=True)
    nueva = not f.exists()
    f.write_text(f"---\nname: {s}\ndescription: {descripcion}\n---\n\n{cuerpo}\n", encoding="utf-8")
    usos = _usos()
    u = usos.setdefault(s, {"usos": 0, "creada": time.time(), "origen": origen})
    u["actualizada"] = time.time()
    _guardar_usos(usos)
    return {"nombre": s, "nueva": nueva, "ruta": str(f)}


def guardar_texto(nombre: str, texto: str) -> dict:
    """Guarda el SKILL.md tal cual lo escribe el usuario en la app (con o sin cabecera)."""
    meta, cuerpo = _partir(texto)
    return guardar(nombre or meta.get("name", ""), meta.get("description", "") or (cuerpo.strip().splitlines() or [""])[0][:200],
                   cuerpo, origen="usuario")


MAX_IMPORTADA = 60000          # caracteres del SKILL.md importado (las de otros agentes pueden ser largas)
MAX_ARCHIVOS = 60              # archivos de apoyo que se copian de una carpeta de habilidad
MAX_ARCHIVO_BYTES = 5 * 1024 * 1024
MAX_TOTAL_BYTES = 40 * 1024 * 1024
MAX_VISTOS = 3000              # archivos que se miran como mucho al buscar los de apoyo
NO_COPIAR = {".git", "node_modules", "__pycache__", ".venv", "venv"}


def _leer_origen(origen: str) -> tuple[str, Path | None, str]:
    """(texto del SKILL.md, carpeta con los archivos de apoyo o None, de dónde viene)."""
    origen = (origen or "").strip().strip('"')
    if re.match(r"https?://", origen):
        import httpx
        url = origen
        # un enlace de GitHub a la página del archivo -> el archivo en bruto
        m = re.match(r"https://github\.com/([^/]+)/([^/]+)/blob/(.+)", url)
        if m:
            url = f"https://raw.githubusercontent.com/{m.group(1)}/{m.group(2)}/{m.group(3)}"
        r = httpx.get(url, timeout=30, follow_redirects=True)
        r.raise_for_status()
        if len(r.content) > MAX_IMPORTADA * 4:
            raise ValueError("el archivo del enlace es demasiado grande para ser una habilidad")
        tipo = r.headers.get("content-type", "")
        if "html" in tipo and not url.endswith((".md", ".txt")):
            raise ValueError("ese enlace es una página web, no un archivo .md (busca el enlace «raw» del SKILL.md)")
        return r.text, None, url
    ruta = Path(os.path.expandvars(os.path.expanduser(origen))).resolve()
    if ruta.is_dir():
        f = ruta / "SKILL.md"
        if not f.is_file():
            candidatos = sorted(ruta.glob("*.md"))
            if len(candidatos) != 1:
                raise ValueError(f"en {ruta} no hay un SKILL.md")
            f = candidatos[0]
        return f.read_text(encoding="utf-8", errors="replace"), ruta, str(f)
    if ruta.is_file():
        if ruta.stat().st_size > MAX_IMPORTADA * 4:
            raise ValueError("ese archivo es demasiado grande para ser una habilidad")
        texto = ruta.read_text(encoding="utf-8", errors="replace")
        # un SKILL.md dentro de su carpeta: se trae también lo que lo acompaña (scripts, referencias...)
        carpeta = ruta.parent if ruta.name.upper() == "SKILL.MD" else None
        return texto, carpeta, str(ruta)
    raise ValueError(f"no existe {ruta}")


def importar(origen: str, nombre: str = "") -> dict:
    """Guarda tal cual una habilidad hecha (un SKILL.md, su carpeta o un enlace), sin reescribirla."""
    texto, carpeta, de_donde = _leer_origen(origen)
    texto = texto.replace("\r\n", "\n").strip() + "\n"
    if len(texto) > MAX_IMPORTADA:
        raise ValueError(f"la habilidad es demasiado larga ({len(texto)} caracteres, máximo {MAX_IMPORTADA})")
    meta, cuerpo = _partir(texto)
    if not cuerpo.strip():
        raise ValueError("el archivo no tiene instrucciones")
    nombre_final = slug(nombre or meta.get("name") or (carpeta.name if carpeta else Path(de_donde).stem))
    if not nombre_final or nombre_final == "skill":
        nombre_final = slug(next((l.lstrip("# ").strip() for l in cuerpo.splitlines() if l.strip()), "")) or "habilidad"
    descripcion = meta.get("description") or ""
    if not meta:   # sin cabecera: se le pone una para que salga bien en la lista
        primera = next((l.lstrip("# ").strip() for l in cuerpo.splitlines() if l.strip()), "")
        descripcion = primera[:200]
        texto = f"---\nname: {nombre_final}\ndescription: {descripcion}\n---\n\n{cuerpo.strip()}\n"
    destino = CARPETA / nombre_final
    nueva = not destino.exists()
    # se monta aparte y luego se cambia de sitio: así nunca queda a medias, y vale aunque el origen sea la propia
    # carpeta instalada
    obra = CARPETA / f".importando-{nombre_final}"
    if obra.exists():
        shutil.rmtree(obra)
    obra.mkdir(parents=True)
    copiados: list[str] = []
    try:
        (obra / "SKILL.md").write_text(texto, encoding="utf-8")
        for rel in (_archivos_de_apoyo(carpeta) if carpeta is not None else []):
            (obra / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(carpeta / rel, obra / rel)
            copiados.append(rel.as_posix())
        if destino.exists():   # la que había con ese nombre no se pierde: queda una copia (la última)
            copia = CARPETA / ".anteriores" / nombre_final
            if copia.exists():
                shutil.rmtree(copia)
            copia.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(destino), str(copia))
        obra.rename(destino)
    finally:
        if obra.exists():
            shutil.rmtree(obra, ignore_errors=True)
    usos = _usos()
    u = usos.setdefault(nombre_final, {"usos": 0, "creada": time.time()})
    u.update(origen="importada", de=de_donde, actualizada=time.time())
    _guardar_usos(usos)
    return {"nombre": nombre_final, "titulo": meta.get("name") or nombre_final, "descripcion": descripcion,
            "nueva": nueva, "archivos": copiados, "ruta": str(destino / "SKILL.md"), "de": de_donde}


def _archivos_de_apoyo(carpeta: Path) -> list[Path]:
    """Lo que acompaña al SKILL.md (scripts, referencias...), con tope: si alguien señala una carpeta enorme por
    error (su carpeta de usuario), no se recorre entera ni se copia medio disco."""
    res: list[Path] = []
    total = vistos = 0
    for raiz, dirs, archivos in os.walk(carpeta):
        dirs[:] = sorted(d for d in dirs if d not in NO_COPIAR and not d.startswith("."))
        for nombre in sorted(archivos):
            vistos += 1
            f = Path(raiz) / nombre
            if nombre.upper() == "SKILL.MD" and Path(raiz) == carpeta:
                continue
            try:
                tam = f.stat().st_size
            except OSError:
                continue
            if tam > MAX_ARCHIVO_BYTES or total + tam > MAX_TOTAL_BYTES:
                continue
            res.append(f.relative_to(carpeta))
            total += tam
            if len(res) >= MAX_ARCHIVOS:
                return res
        if vistos > MAX_VISTOS:
            break
    return res


def archivos_de(nombre: str) -> list[str]:
    """Archivos de apoyo de una habilidad (todo lo de su carpeta menos el SKILL.md)."""
    d = CARPETA / slug(nombre)
    if not d.is_dir():
        return []
    return [str(f.relative_to(d)).replace("\\", "/") for f in sorted(d.rglob("*"))
            if f.is_file() and f.name.upper() != "SKILL.MD"][:MAX_ARCHIVOS]


def borrar(nombre: str) -> bool:
    d = CARPETA / slug(nombre)
    if not d.is_dir():
        return False
    shutil.rmtree(d)
    usos = _usos()
    usos.pop(slug(nombre), None)
    _guardar_usos(usos)
    return True


def marcar_uso(nombre: str) -> None:
    usos = _usos()
    u = usos.setdefault(slug(nombre), {"usos": 0, "creada": time.time(), "origen": "usuario"})
    u["usos"] = int(u.get("usos", 0)) + 1
    u["ultimo"] = time.time()
    _guardar_usos(usos)


def peticion_aprender(nombre: str = "") -> str:
    """Lo que se le manda al modelo con /aprende (app y terminal)."""
    extra = f" Llámala «{slug(nombre)}»." if slug(nombre) else ""
    return ("Apréndete cómo se hace lo que acabamos de hacer en esta conversación: guárdalo ahora como habilidad con "
            "skill(action='save')." + extra + " En instructions pon los pasos numerados que de verdad funcionaron, con las "
            "rutas, comandos, webs y ajustes exactos, y avisa de lo que falló para no repetirlo. En description, una línea "
            "que diga cuándo usarla. Después dime en una frase qué has guardado.")


def indice_prompt(maximo: int = 40) -> str:
    """Lista corta para el prompt de sistema (vacía si no hay ninguna)."""
    lista = listar()[:maximo]
    if not lista:
        return ""
    lineas = [f"- {h['nombre']}: {h['descripcion']}" for h in lista]
    return ("# Tus habilidades\nProcedimientos que ya sabes hacer en este PC (los aprendiste con el usuario). Si la "
            "petición encaja con una, ábrela con skill(action='use', name=...) ANTES de empezar y sigue sus pasos. También si solo te preguntan cómo se hace o qué hace falta: contesta con lo que dice la habilidad, no de memoria:\n"
            + "\n".join(lineas))
