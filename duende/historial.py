"""Recordar conversaciones pasadas: índice de texto completo (SQLite FTS5) de lo hablado con el duende.

Indexa lo que el usuario escribió, las respuestas finales y los archivos y comandos que se tocaron, de las
conversaciones de la terminal. El índice se pone al día solo antes de cada búsqueda (solo
relee los archivos que han cambiado) y vive en ~/.duende/historial.db: todo en local.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import sqlite3
import threading
import time
import unicodedata
from pathlib import Path

from . import config

DB = config.HOME / "historial.db"
_candado = threading.Lock()

VACIAS = set("""a al algo como con de del el ella ellos en era es esa ese eso esta este esto estos fue ha han hay la las
le les lo los mas me mi mis muy no nos o os para pero por que se si sin sobre su sus te tu tus un una uno unos y ya yo
the and for with you que cual cuando donde hice hicimos dije dijiste ayer otro dia vez antes eso aquello""".split())

DIAS = ["lun", "mar", "mié", "jue", "vie", "sáb", "dom"]
MESES = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]


def _conectar() -> sqlite3.Connection:
    DB.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB, timeout=10)
    c.execute("CREATE TABLE IF NOT EXISTS archivos (ruta TEXT PRIMARY KEY, mtime REAL, sesion TEXT)")
    c.execute("CREATE VIRTUAL TABLE IF NOT EXISTS trozos USING fts5(texto, titulo, sesion UNINDEXED, n UNINDEXED, "
              "rol UNINDEXED, t UNINDEXED, tokenize='unicode61 remove_diacritics 2')")
    return c


def _plano(texto: str) -> str:
    return " ".join(str(texto or "").split())


def _sin_markdown(texto: str) -> str:
    """Respuestas del duende sin los símbolos de markdown (para buscar y para enseñar fragmentos limpios)."""
    t = re.sub(r"```[a-zA-Z0-9_+-]*", " ", str(texto or ""))
    t = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", t)   # enlaces e imágenes: solo el texto
    t = re.sub(r"[`*_#>|~]+", "", t)
    return re.sub(r"^\s*[-+]\s+", "", t, flags=re.M)


def _trozos_movil(d: dict) -> list[tuple]:
    """(n, rol, t, texto) de una conversación guardada con eventos."""
    res = []
    for e in d.get("eventos", []):
        tipo, n, t = e.get("tipo"), e.get("n", 0), e.get("t", 0)
        if tipo == "usuario" and e.get("aprender"):
            res.append((n, "tú", t, "(le pidió que lo guardara como habilidad)"))
        elif tipo == "usuario" and e.get("texto"):
            res.append((n, "tú", t, e["texto"]))
        elif tipo == "nota" and e.get("texto"):
            res.append((n, "tú", t, e["texto"]))
        elif tipo == "fin" and e.get("final"):
            res.append((n, "duende", t, _sin_markdown(e["final"])))
        elif tipo == "herramienta":
            a = e.get("args") or {}
            if e.get("nombre") in ("write_file", "edit_file") and a.get("path"):
                res.append((n, "archivo", t, str(a["path"])))
            elif e.get("nombre") == "run_command" and a.get("command"):
                res.append((n, "comando", t, str(a["command"])[:400]))
            elif e.get("nombre") in ("web_search", "web_fetch") and (a.get("query") or a.get("url")):
                res.append((n, "web", t, str(a.get("query") or a.get("url"))[:300]))
    return res


def _trozos_cli(d: dict, t0: float) -> list[tuple]:
    """Sesiones antiguas de la terminal (~/.duende/sesiones): solo tienen los mensajes del modelo."""
    res = []
    for i, m in enumerate(d.get("mensajes", [])[1:], start=1):
        c = m.get("content")
        if m.get("role") == "user" and isinstance(c, str) and not c.startswith("["):
            res.append((i, "tú", t0, c))
        elif m.get("role") == "assistant" and isinstance(c, str) and c.strip() and not m.get("tool_calls"):
            res.append((i, "duende", t0, _sin_markdown(c)))
    return res


def actualizar() -> int:
    """Reindexa los archivos de conversación nuevos o cambiados. Devuelve cuántos ha releído."""
    fuentes = [(f, "movil") for f in (config.HOME / "conversaciones").glob("*.json")] + \
              [(f, "cli") for f in config.SESIONES.glob("*.json")]
    hechos = 0
    with _candado:
        c = _conectar()
        try:
            vistos = dict(c.execute("SELECT ruta, mtime FROM archivos").fetchall())
            existentes = set()
            for f, tipo in fuentes:
                ruta = str(f)
                existentes.add(ruta)
                try:
                    mt = f.stat().st_mtime
                except OSError:
                    continue
                if vistos.get(ruta) == mt:
                    continue
                try:
                    d = json.loads(f.read_text(encoding="utf-8"))
                except Exception:
                    continue
                if tipo == "movil":
                    sesion, titulo = d.get("id") or f.stem, d.get("titulo") or ""
                    trozos = _trozos_movil(d)
                else:
                    sesion = "cli:" + f.stem
                    try:
                        t0 = dt.datetime.fromisoformat(d.get("fecha", "")).timestamp()
                    except ValueError:
                        t0 = mt
                    titulo = next((_plano(t)[:60] for _, r, _, t in _trozos_cli(d, t0) if r == "tú"), "Terminal")
                    trozos = _trozos_cli(d, t0)
                c.execute("DELETE FROM trozos WHERE sesion = ?", (sesion,))
                c.executemany("INSERT INTO trozos (texto, titulo, sesion, n, rol, t) VALUES (?, ?, ?, ?, ?, ?)",
                              [(_plano(tx)[:4000], titulo, sesion, n, rol, t) for n, rol, t, tx in trozos])
                c.execute("INSERT OR REPLACE INTO archivos (ruta, mtime, sesion) VALUES (?, ?, ?)", (ruta, mt, sesion))
                hechos += 1
            for ruta, in c.execute("SELECT ruta FROM archivos").fetchall():   # conversaciones borradas
                if ruta not in existentes:
                    s = c.execute("SELECT sesion FROM archivos WHERE ruta = ?", (ruta,)).fetchone()
                    if s:
                        c.execute("DELETE FROM trozos WHERE sesion = ?", (s[0],))
                    c.execute("DELETE FROM archivos WHERE ruta = ?", (ruta,))
            c.commit()
        finally:
            c.close()
    return hechos


def _consulta(q: str) -> str:
    t = unicodedata.normalize("NFKD", q.lower())
    t = "".join(ch for ch in t if not unicodedata.combining(ch))
    palabras = [p for p in re.findall(r"[a-z0-9ñ._\-]+", t) if len(p) >= 2 and p not in VACIAS]
    palabras = list(dict.fromkeys(palabras))[:12]
    return " OR ".join(f'"{p}"*' for p in palabras)


def fecha_corta(t: float) -> str:
    d = dt.datetime.fromtimestamp(t)
    hoy = dt.date.today()
    if d.date() == hoy:
        return f"hoy {d:%H:%M}"
    if (hoy - d.date()).days == 1:
        return f"ayer {d:%H:%M}"
    return f"{DIAS[d.weekday()]} {d.day} {MESES[d.month - 1]}" + (f" {d.year}" if d.year != hoy.year else "")


def buscar(q: str, dias: int | None = None, limite: int = 6, excluir: str | None = None) -> list[dict]:
    """Conversaciones que hablan de q, las más relevantes primero, con sus mejores fragmentos."""
    consulta = _consulta(q)
    if not consulta:
        return []
    actualizar()
    desde = time.time() - dias * 86400 if dias else 0
    with _candado:
        c = _conectar()
        try:
            filas = c.execute(
                "SELECT sesion, titulo, n, rol, t, snippet(trozos, 0, '«', '»', ' … ', 24), bm25(trozos, 1.0, 0.6) AS r "
                "FROM trozos WHERE trozos MATCH ? AND t >= ? ORDER BY r LIMIT 120", (consulta, desde)).fetchall()
        except sqlite3.OperationalError:
            return []
        finally:
            c.close()
    grupos: dict[str, dict] = {}
    vistos: set[str] = set()
    for sesion, titulo, n, rol, t, frag, rango in filas:
        if sesion == excluir:
            continue
        huella = hashlib.md5(_plano(frag).lower().encode()).hexdigest()
        if huella in vistos:   # la misma frase en la copia de la terminal y en la compartida
            continue
        vistos.add(huella)
        g = grupos.setdefault(sesion, {"id": sesion, "titulo": titulo or "Conversación", "t": t, "rango": rango,
                                       "fragmentos": []})
        g["t"] = max(g["t"], t)
        if len(g["fragmentos"]) < 3:
            g["fragmentos"].append({"n": n, "rol": rol, "texto": _plano(frag)[:300]})
    res = sorted(grupos.values(), key=lambda g: g["rango"])[:max(1, min(limite, 12))]
    for g in res:
        g["fecha"] = fecha_corta(g["t"])
        g["fragmentos"].sort(key=lambda x: x["n"])
    return res


def como_texto(res: list[dict]) -> str:
    if not res:
        return "No encuentro nada sobre eso en las conversaciones anteriores."
    lineas = [f"{len(res)} conversación(es) encontradas (de más a menos relevante):"]
    for i, g in enumerate(res, 1):
        lineas.append(f"\n[{i}] «{g['titulo']}» · {g['fecha']} (id {g['id']})")
        for fr in g["fragmentos"]:
            lineas.append(f"  - {fr['rol']}: {fr['texto']}")
    return "\n".join(lineas)
