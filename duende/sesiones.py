"""Conversaciones guardadas: eventos para pintar + mensajes del modelo, en ~/.duende/conversaciones/<id>.json.

Mientras una terminal trabaja en una conversación deja un <id>.lock para que otra no escriba a la vez.
"""
from __future__ import annotations

import base64
import io
import json
import os
import re
import threading
import time
from pathlib import Path

from . import config, fondo
from .agente import Agente, Oyente
from .llm import Respuesta
from .tools.base import Resultado

SESIONES_DIR = config.HOME / "conversaciones"


MENCION = re.compile(r'(?:(?<=\s)|^)@(?:"([^"\n]+)"|([^\s"@]+))')
NO_LISTAR = {".git", "node_modules", ".venv", "venv", "__pycache__", ".mypy_cache", ".pytest_cache", "dist", "build",
             ".next", "target", ".gradle", ".idea", ".cache", "site-packages", "$RECYCLE.BIN", "AppData"}


def resolver_menciones(texto: str, cwd: Path) -> list[str]:
    """@archivo o @"ruta con espacios" del mensaje -> rutas absolutas que existen (para que el modelo no adivine)."""
    res = []
    for m in MENCION.finditer(texto or ""):
        bruto = (m.group(1) or m.group(2) or "").rstrip(".,;:)!?")
        if not bruto:
            continue
        ruta = Path(os.path.expandvars(os.path.expanduser(bruto)))
        if not ruta.is_absolute():
            ruta = cwd / ruta
        try:
            ruta = ruta.resolve()
        except OSError:
            continue
        if ruta.exists() and str(ruta) not in res:
            res.append(str(ruta))
        if len(res) >= 10:
            break
    return res


def buscar_rutas(cwd: Path, q: str, maximo: int = 20) -> list[dict]:
    """Archivos y carpetas bajo cwd que encajan con q (subsecuencia, como el «ir a archivo» de los editores)."""
    q = q.lower().replace("\\", "/").strip()
    encontrados: list[tuple[str, bool]] = []
    pila = [(cwd, 0)]
    while pila and len(encontrados) < 6000:
        carpeta, prof = pila.pop()
        try:
            entradas = list(os.scandir(carpeta))
        except OSError:
            continue
        for e in entradas:
            if e.name in NO_LISTAR or e.name.startswith((".", "~$")) and e.name not in (".env",):
                continue
            try:
                es_dir = e.is_dir(follow_symlinks=False)
            except OSError:
                continue
            rel = os.path.relpath(e.path, cwd).replace("\\", "/")
            encontrados.append((rel, es_dir))
            if es_dir and prof < 5:
                pila.append((Path(e.path), prof + 1))

    def nota(rel: str) -> float | None:
        r = rel.lower()
        if not q:
            return float(r.count("/")) * 10 + len(r) / 100
        base = r.rsplit("/", 1)[-1]
        if q in base:
            return (0 if base.startswith(q) else 1) + len(r) / 1000
        if q in r:
            return 2 + len(r) / 1000
        i = 0
        for ch in r:   # subsecuencia: «svc/ap» encuentra «services/api.py»
            if i < len(q) and ch == q[i]:
                i += 1
        return 3 + len(r) / 1000 if i == len(q) else None

    puntuados = [(n, rel, d) for rel, d in encontrados if (n := nota(rel)) is not None]
    puntuados.sort()
    return [{"ruta": rel + ("/" if d else ""), "carpeta": d} for _, rel, d in puntuados[:maximo]]


def _cerrar_shells(s) -> None:
    """Al quitar una conversación, sus shells (y ventanas de terminal) ya no las usa nadie."""
    try:
        if s is not None and getattr(s, "agente", None) is not None:
            from .tools.shells import cerrar_todas
            cerrar_todas(s.agente.ctx)
    except Exception:
        pass

class SesionMovil:
    def __init__(self, id: str, titulo: str = "", cwd: Path | None = None, origen: str = "pc"):
        self.id = id
        self.titulo = titulo
        self.origen = origen          # dónde se empezó (siempre «pc» en esta versión)
        self.mtime = 0.0              # cuándo la escribimos/leímos por última vez (para ver si la cambió el otro)
        self.creada = time.time()
        self.actualizada = time.time()
        self.eventos: list[dict] = []
        self.candado = threading.Lock()
        self.ocupada = False
        self.agente: Agente | None = None
        self.cwd = cwd or Path.home()
        self.esperas: dict[str, dict] = {}   # id -> {"evento": threading.Event, "valor": ...}
        self.fijada = False                  # anclada arriba en la lista
        self.generacion = 0                  # sube al rebobinar: los clientes recargan los eventos
        self.puntos: dict[str, dict] = {}    # n del mensaje del usuario -> {mensajes, copias} para rebobinar
        self.tokens = 0
        self.contexto = 0
        self.notas: list[dict] = []          # lo que escribe el usuario MIENTRAS trabaja: [{id, texto}]

    def sacar_notas(self, solo_mirar: bool = False) -> list[dict]:
        with self.candado:
            if solo_mirar:
                return list(self.notas)
            notas, self.notas = self.notas, []
            return notas

    # eventos -------------------------------------------------------
    def emitir(self, tipo: str, **datos) -> None:
        with self.candado:
            ev = {"n": len(self.eventos), "tipo": tipo, "t": round(time.time(), 2), **datos}
            # los trozos de texto/pensamiento se juntan con el anterior si es del mismo tipo (menos eventos)
            if tipo in ("texto", "pensamiento") and self.eventos and self.eventos[-1]["tipo"] == tipo \
                    and not self.eventos[-1].get("cerrado") and time.time() - self.eventos[-1]["t"] < 30:
                self.eventos[-1]["delta"] += datos.get("delta", "")
                self.eventos[-1]["v"] = self.eventos[-1].get("v", 0) + 1
                return
            self.eventos.append(ev)
            self.actualizada = time.time()

    def cerrar_trozo(self):
        with self.candado:
            if self.eventos and self.eventos[-1]["tipo"] in ("texto", "pensamiento"):
                self.eventos[-1]["cerrado"] = True

    def desde(self, n: int, versiones: dict) -> list[dict]:
        """Eventos nuevos y los trozos que han crecido desde la última vez (versiones: n -> v)."""
        with self.candado:
            res = [dict(e) for e in self.eventos[n:]]
            for k, v in list(versiones.items()):
                if k < len(self.eventos) and self.eventos[k].get("v", 0) != v and k < n:
                    res.insert(0, dict(self.eventos[k]))
            return res

    # disco ---------------------------------------------------------
    def guardar(self):
        SESIONES_DIR.mkdir(parents=True, exist_ok=True)
        mensajes = _sin_imagenes(self.agente.mensajes) if self.agente else getattr(self, "_mensajes_guardados", [])
        with self.candado:
            eventos = [dict(e) for e in self.eventos]
        datos = {"id": self.id, "titulo": self.titulo, "creada": self.creada, "actualizada": self.actualizada,
                 "cwd": str(self.cwd), "origen": self.origen, "eventos": eventos, "mensajes": mensajes,
                 "fijada": self.fijada, "generacion": self.generacion, "puntos": self.puntos,
                 "tokens": self.tokens, "contexto": self.contexto}
        tmp = SESIONES_DIR / f"{self.id}.json.tmp"
        tmp.write_text(json.dumps(datos, ensure_ascii=False, default=str), encoding="utf-8")
        destino = SESIONES_DIR / f"{self.id}.json"
        tmp.replace(destino)
        self.mtime = destino.stat().st_mtime

    # quién la está usando ahora (para que dos terminales no escriban a la vez) -----
    def bloquear(self, quien: str):
        SESIONES_DIR.mkdir(parents=True, exist_ok=True)   # en una instalación nueva aún no existe
        (SESIONES_DIR / f"{self.id}.lock").write_text(json.dumps({"quien": quien, "t": time.time()}), encoding="utf-8")

    def desbloquear(self):
        (SESIONES_DIR / f"{self.id}.lock").unlink(missing_ok=True)

    def bloqueada_por(self) -> str | None:
        f = SESIONES_DIR / f"{self.id}.lock"
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
            return d["quien"] if time.time() - d["t"] < 1800 else None
        except Exception:
            return None

    @classmethod
    def cargar(cls, ruta: Path) -> "SesionMovil":
        d = json.loads(ruta.read_text(encoding="utf-8"))
        s = cls(d["id"], d.get("titulo", ""), Path(d.get("cwd") or Path.home()), d.get("origen", "pc"))
        s.creada, s.actualizada = d.get("creada", time.time()), d.get("actualizada", time.time())
        s.mtime = ruta.stat().st_mtime
        s.eventos = d.get("eventos", [])
        for e in s.eventos:
            e["cerrado"] = True
        s._mensajes_guardados = d.get("mensajes", [])
        s.fijada = bool(d.get("fijada"))
        s.generacion = int(d.get("generacion", 0))
        s.puntos = d.get("puntos") or {}
        s.tokens, s.contexto = int(d.get("tokens", 0)), int(d.get("contexto", 0))
        return s

    def vista_previa(self) -> str:
        for e in reversed(self.eventos):
            if e.get("tipo") == "fin" and e.get("final"):
                return " ".join(e["final"].split())[:140]
            if e.get("tipo") == "usuario" and e.get("texto"):
                return " ".join(e["texto"].split())[:140]
        return ""

    def mensajes_actuales(self) -> list:
        return self.agente.mensajes if self.agente else getattr(self, "_mensajes_guardados", [])

    def resumen(self) -> dict:
        otro = self.bloqueada_por()
        return {"id": self.id, "titulo": self.titulo or "Conversación nueva", "creada": self.creada,
                "actualizada": self.actualizada, "ocupada": self.ocupada or otro == "pc", "eventos": len(self.eventos),
                "origen": self.origen, "en_pc": otro == "pc", "trabajando": self.ocupada, "cwd": str(self.cwd),
                "fijada": self.fijada, "previa": self.vista_previa(), "generacion": self.generacion,
                "tokens": self.tokens, "contexto": self.contexto, "esperando": bool(self.esperas)}




def _sin_imagenes(mensajes):
    salida = []
    for m in mensajes:
        if isinstance(m.get("content"), list):
            m = dict(m)
            m["content"] = [p if p.get("type") != "image_url" else {"type": "text", "text": "[imagen]"} for p in m["content"]]
        salida.append(m)
    return salida


def _args_cortos(args: dict) -> dict:
    """Argumentos de una herramienta para la UI, sin contenidos enormes."""
    salida = {}
    for k, v in (args or {}).items():
        if isinstance(v, str) and len(v) > 2000:
            v = v[:2000] + f"… (+{len(v) - 2000} caracteres)"
        salida[k] = v
    return salida


def miniatura(data_url: str, ancho: int = 900) -> str | None:
    try:
        from PIL import Image
        b = base64.b64decode(data_url.split(",", 1)[1])
        im = Image.open(io.BytesIO(b)).convert("RGB")
        if im.width > ancho:
            im = im.resize((ancho, round(im.height * ancho / im.width)), Image.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=72)
        return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
    except Exception:
        return None


class OyentePuente(Oyente):
    def __init__(self, s: SesionMovil):
        self.s = s
        self.t0 = time.time()

    def inicio_paso(self, n):
        self.t0 = time.time()
        self.s.cerrar_trozo()

    def pensamiento(self, trozo):
        self.s.emitir("pensamiento", delta=trozo)

    def texto(self, trozo):
        self.s.emitir("texto", delta=trozo)

    def preparando_herramienta(self, nombre):
        self.s.cerrar_trozo()
        if nombre and nombre != getattr(self, "_preparando", None):
            self._preparando = nombre
            self.s.emitir("preparando", nombre=nombre)

    def fin_respuesta(self, r: Respuesta):
        self._preparando = None
        self.s.cerrar_trozo()
        if r.razonamiento.strip():
            self.s.emitir("pensado", segundos=round(r.segundos, 1))

    def _id(self):
        return getattr(self.s.agente, "llamada_actual", "") if self.s.agente else ""

    def herramienta_inicio(self, nombre, args, resumen):
        self.s.emitir("herramienta", nombre=nombre, resumen=resumen[:300], id=self._id(), args=_args_cortos(args))

    def herramienta_fin(self, nombre, args, res: Resultado, segundos):
        from .ui import resumen_resultado
        datos = {"nombre": nombre, "error": res.error, "segundos": round(segundos, 1), "id": self._id(),
                 "resumen": (res.texto.strip().splitlines() or [""])[0][:300] if res.error else resumen_resultado(nombre, res.texto),
                 "texto": res.texto[-1500:] if nombre in ("run_command", "process") else "",
                 # la salida completa (para quien quiera pintar la tarjeta desplegada)
                 "salida": res.texto[:6000] if nombre != "screenshot" else "",
                 "args": _args_cortos(args)}
        vista = res.vista or {}
        if vista.get("diff"):
            datos["diff"] = "\n".join(vista["diff"].splitlines()[:80])
            datos["diff_completo"] = "\n".join(vista["diff"].splitlines()[:600])
            datos["mas"], datos["menos"] = vista.get("mas", 0), vista.get("menos", 0)
        if vista.get("todo"):
            datos["todo"] = vista["todo"]
        if vista.get("rutinas"):
            datos["rutinas"] = vista["rutinas"]
        if vista.get("habilidad"):
            datos["habilidad"] = vista["habilidad"]
        if vista.get("recuerdos") is not None:
            datos["recuerdos"] = vista["recuerdos"]
        if vista.get("mostrar"):
            datos["mostrar"] = vista["mostrar"]
            datos["pie"] = vista.get("pie", "")
        if res.imagenes:
            m = miniatura(res.imagenes[-1], 1400 if nombre == "show_image" else 900)
            if m:
                datos["imagen"] = m
        self.s.emitir("resultado", **datos)

    def aviso(self, texto):
        self.s.emitir("aviso", texto=texto)

    def compactando(self):
        self.s.emitir("aviso", texto="El contexto está casi lleno: resumo lo anterior para seguir.")

    def notas_leidas(self, ids):
        self.s.cerrar_trozo()
        self.s.emitir("nota_leida", ids=list(ids))

    def aviso_fondo(self, avisos):
        """A mitad de turno: se apunta «terminó en segundo plano…» donde le llegó."""
        self.s.cerrar_trozo()
        self.s.emitir("aviso_fondo", avisos=[fondo.resumen(a) for a in avisos], mal=any(fondo.es_malo(a) for a in avisos))
