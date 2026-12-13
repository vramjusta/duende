"""Procesos en segundo plano con aviso.

run_command(background=true) apunta cada proceso en ctx.datos["procesos"] y se lo pasa al vigilante de esa
conversación. Un hilo mira cada segundo: cuando un proceso termina, o cuando en su salida aparece el texto que se pidió
vigilar (watch), deja un aviso en la cola y llama a `al_aviso`. Con eso la pantalla (la terminal)
despierta a Duende si estaba parado. Si estaba trabajando, el agente recoge los avisos entre paso y paso, igual que
las notas del usuario. Así no tiene que ir mirando cómo va (gasta pasos y contexto): le llega solo, como a Claude Code.
"""
from __future__ import annotations

import re
import threading
import time
from pathlib import Path

INTERVALO = 1.0          # cada cuánto mira (segundos)
LINEAS_COLA = 15         # últimas líneas de la salida que van con el aviso
MAX_COLA = 2500          # caracteres como mucho de esas líneas
MAX_LEER = 1_000_000     # bytes nuevos que lee de cada vez al buscar el texto vigilado
LARGO_PARA_WINDOWS = 30  # lo que dure más que esto (segundos) avisa también con una notificación de Windows


def decodificar(b: bytes) -> str:
    for cod in ("utf-8", "cp850", "cp1252"):
        try:
            return b.decode(cod)
        except UnicodeDecodeError:
            continue
    return b.decode("utf-8", "replace")


def cola(texto: str) -> str:
    """Las últimas líneas con algo escrito."""
    lineas = [x.rstrip() for x in texto.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    while lineas and not lineas[-1]:
        lineas.pop()
    return "\n".join(lineas[-LINEAS_COLA:])[-MAX_COLA:]


def duracion(segundos: float) -> str:
    s = int(round(segundos))
    if s < 60:
        return f"{s} s"
    m, s = divmod(s, 60)
    if m < 60:
        return f"{m} min {s} s" if s else f"{m} min"
    h, m = divmod(m, 60)
    return f"{h} h {m} min"


def patron(texto: str | None):
    """Lo que hay que vigilar: una regex sin distinguir mayúsculas, o el texto tal cual si no es una regex válida."""
    if not texto or not str(texto).strip():
        return None
    try:
        return re.compile(str(texto), re.I)
    except re.error:
        return re.compile(re.escape(str(texto)), re.I)


def buscar_linea(p, texto: str) -> str | None:
    """La línea donde aparece el patrón, o None."""
    m = p.search(texto)
    if not m:
        return None
    inicio = texto.rfind("\n", 0, m.start()) + 1
    fin = texto.find("\n", m.end())
    return texto[inicio: fin if fin != -1 else len(texto)].strip()[:300]


class Vigilante:
    def __init__(self):
        self.candado = threading.Lock()
        self.avisos: list[dict] = []
        self.al_aviso = None              # función sin argumentos: la pone la pantalla para despertar a Duende
        self._procesos: dict[str, dict] = {}
        self._hilo: threading.Thread | None = None

    # ------------------------------------------------------------------ apuntar
    def vigilar(self, pid: str, info: dict) -> None:
        """info es el mismo diccionario de ctx.datos["procesos"]: proc, log, cmd, inicio, y aquí avisar/patron."""
        info.setdefault("avisar", True)
        info.setdefault("leido", 0)
        info.setdefault("resto", "")
        with self.candado:
            self._procesos[pid] = info
            if self._hilo is None:
                self._hilo = threading.Thread(target=self._bucle, name="duende-vigilante", daemon=True)
                self._hilo.start()

    def visto(self, pid: str, fin: bool = True, texto: bool = False) -> None:
        """El modelo ya lo ha visto él (process output/wait/kill): no hace falta avisarle otra vez."""
        with self.candado:
            info = self._procesos.get(pid)
            if info is not None:
                if fin:
                    info["avisar"] = False
                if texto:
                    info["patron_visto"] = info["patron_consumido"] = True
            self.avisos = [a for a in self.avisos
                           if not (a["id"] == pid and ((fin and a["tipo"] == "terminado") or (texto and a["tipo"] == "coincide")))]

    def empujar(self, aviso: dict) -> None:
        """Un aviso que viene de fuera del bucle (p. ej. una shell persistente): a la cola y despertar a Duende."""
        with self.candado:
            self.avisos.append(aviso)
        cb = self.al_aviso
        if cb is not None:
            try:
                cb()
            except Exception:
                pass

    # --------------------------------------------------------------------- cola
    def sacar(self, solo_mirar: bool = False) -> list[dict]:
        with self.candado:
            if solo_mirar:
                return list(self.avisos)
            avisos, self.avisos = self.avisos, []
            return avisos

    # ----------------------------------------------------------------- el hilo
    def _bucle(self) -> None:
        while True:
            time.sleep(INTERVALO)
            with self.candado:
                pendientes = [(k, v) for k, v in self._procesos.items() if not v.get("fin_visto")]
                if not pendientes:   # nada que vigilar: el hilo se va (vigilar() lo vuelve a arrancar)
                    self._hilo = None
                    return
            nuevos: list[dict] = []
            for pid, info in pendientes:
                try:
                    nuevos.extend(self._mirar(pid, info))
                except Exception:
                    info["fin_visto"] = True   # que un proceso raro no tumbe al vigilante
            if nuevos:
                with self.candado:
                    # mientras miraba (sin el candado) el modelo pudo verlo él con process wait/output/kill
                    nuevos = [a for a in nuevos if self._sigue_valiendo(a)]
                    self.avisos.extend(nuevos)
                cb = self.al_aviso
                if nuevos and cb is not None:
                    try:
                        cb()
                    except Exception:
                        pass

    def _sigue_valiendo(self, a: dict) -> bool:
        info = self._procesos.get(a["id"], {})
        if a["tipo"] == "terminado":
            return info.get("avisar", True)
        return not info.get("patron_consumido")

    def _leer_nuevo(self, info: dict) -> str:
        log = Path(info["log"])
        if not log.exists():
            return ""
        with open(log, "rb") as f:
            f.seek(info["leido"])
            datos = f.read(MAX_LEER)
        info["leido"] += len(datos)
        return decodificar(datos)

    def _mirar(self, pid: str, info: dict) -> list[dict]:
        avisos: list[dict] = []
        terminado = info["proc"].poll() is not None   # primero esto: si ya ha terminado, su salida está completa
        if info.get("patron") is not None and not info.get("patron_visto"):
            nuevo = self._leer_nuevo(info)
            if nuevo:
                texto = info["resto"] + nuevo
                linea = buscar_linea(info["patron"], texto)
                if linea is not None:
                    info["patron_visto"] = True
                    avisos.append({"tipo": "coincide", "id": pid, "cmd": info["cmd"], "patron": info.get("texto_patron", ""),
                                   "linea": linea, "segundos": time.time() - info["inicio"], "sigue": not terminado})
                else:
                    info["resto"] = texto[-500:]   # por si el texto queda partido entre dos lecturas
        if terminado:
            info["fin_visto"] = True
            if info.get("avisar", True):
                log = Path(info["log"])
                avisos.append({"tipo": "terminado", "id": pid, "cmd": info["cmd"], "codigo": info["proc"].returncode,
                               "segundos": time.time() - info["inicio"],
                               "cola": cola(decodificar(log.read_bytes())) if log.exists() else ""})
        return avisos


# ------------------------------------------------------------- lo que está en marcha
_ESC = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07]*\x07")


def _ultima_linea(datos: bytes) -> str:
    """La última línea con algo escrito de un trozo de salida (sin colores de terminal)."""
    texto = _ESC.sub("", decodificar(datos)).replace("\r\n", "\n").replace("\r", "\n")
    for linea in reversed(texto.split("\n")):
        if linea.strip():
            return " ".join(linea.split())[:200]
    return ""


def _cola_archivo(ruta, n: int = 4096) -> bytes:
    try:
        with open(ruta, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - n))
            return f.read()
    except OSError:
        return b""


def en_marcha(ctx) -> list[dict]:
    """Lo que sigue corriendo en segundo plano, para enseñarlo en pantalla: los procesos de run_command y las
    órdenes que siguen en marcha dentro de una shell. Cada uno: id, cmd, segundos, ultima (su última línea).
    Las shells abiertas pero paradas no cuentan: no están haciendo nada."""
    ahora = time.time()
    res = []
    for pid, info in list((ctx.datos.get("procesos") or {}).items()):
        try:
            if info["proc"].poll() is None:
                res.append({"id": pid, "cmd": info["cmd"], "segundos": ahora - info["inicio"],
                            "ultima": _ultima_linea(_cola_archivo(info["log"]))})
        except Exception:
            continue
    for sid, s in list((ctx.datos.get("shells") or {}).items()):
        try:
            p = s.pendiente
            if p and s.viva():
                with s.cerrojo:
                    cola_b = bytes(s.buffer[-4096:])
                res.append({"id": sid, "cmd": p.get("cmd", s.nombre), "segundos": ahora - p.get("inicio", s.inicio),
                            "ultima": _ultima_linea(cola_b)})
        except Exception:
            continue
    return res


# ---------------------------------------------------------------------- ayudas
def vigilante(ctx) -> Vigilante:
    v = ctx.datos.get("vigilante")
    if v is None:
        v = ctx.datos.setdefault("vigilante", Vigilante())
    return v


def hay_avisos(ctx) -> bool:
    v = ctx.datos.get("vigilante")
    return bool(v is not None and v.sacar(solo_mirar=True))


def resumen(a: dict) -> str:
    """Una línea para la pantalla: «p1 terminó bien · 2 min 13 s · npm run build»."""
    cmd = " ".join(a["cmd"].split())
    cmd = cmd if len(cmd) <= 70 else cmd[:67] + "…"
    if a["tipo"] == "shell":
        if a.get("evento") == "fin":
            return f"{a['id']}: terminó la orden (código {a.get('codigo')}) · {cmd}"
        if a.get("evento") == "cerrada":
            return f"{a['id']}: la terminal se ha cerrado"
        return f"{a['id']}: salida nueva en la terminal"
    if a["tipo"] == "terminado":
        estado = "terminó bien" if a["codigo"] == 0 else f"terminó con error (código {a['codigo']})"
        return f"{a['id']} {estado} · {duracion(a['segundos'])} · {cmd}"
    return f"{a['id']}: ha salido «{a['patron']}» · {cmd}"


def es_malo(a: dict) -> bool:
    return a["tipo"] in ("terminado", "shell") and a.get("codigo") not in (0, None)


def texto_para_modelo(avisos: list[dict]) -> str:
    partes = ["[Aviso automático de Duende sobre procesos en segundo plano. No lo ha escrito el usuario]"]
    for a in avisos:
        cmd = a["cmd"][:300]
        if a["tipo"] == "shell":
            salida = f"\n```\n{a['salida']}\n```" if a.get("salida") else " (sin salida nueva)"
            if a.get("evento") == "fin":
                partes.append(f"- En la shell {a['id']} ha terminado la orden `{cmd}` con código {a.get('codigo')}. "
                              f"Salida nueva:{salida}")
            elif a.get("evento") == "cerrada":
                partes.append(f"- La shell {a['id']} se ha cerrado (el usuario cerró la ventana o terminó).{salida}")
            else:
                partes.append(f"- En la shell {a['id']} ha salido texto nuevo (las líneas «⟪usuario⟫ …» las ha escrito "
                              f"el usuario en la ventana):{salida}")
            continue
        if a["tipo"] == "terminado":
            estado = "ha terminado bien (código 0)" if a["codigo"] == 0 else f"ha terminado con código {a['codigo']} (error)"
            salida = f" Últimas líneas de su salida:\n```\n{a['cola']}\n```" if a.get("cola") else " No escribió nada."
            partes.append(f"- El proceso {a['id']} (`{cmd}`) {estado} tras {duracion(a['segundos'])}.{salida}")
        else:
            sigue = " Sigue en marcha." if a.get("sigue") else ""
            partes.append(f"- En la salida del proceso {a['id']} (`{cmd}`) ha aparecido «{a['patron']}», a los "
                          f"{duracion(a['segundos'])}: {a['linea']}.{sigue}")
    partes.append("Cuéntale al usuario en una o dos frases cómo ha ido. Si era un paso de algo que estabas haciendo, sigue "
                  "con lo siguiente. Si no hace falta hacer nada más, no hagas nada más.")
    return "\n".join(partes)


def para_windows(avisos: list[dict]) -> tuple[str, str] | None:
    """(título, texto) de la notificación de Windows, solo para lo que ha tardado (o lo vigilado). None si nada."""
    dignos = [a for a in avisos if not a.get("notificado") and (a["tipo"] == "coincide" or a["segundos"] >= LARGO_PARA_WINDOWS)]
    for a in avisos:
        a["notificado"] = True
    if not dignos:
        return None
    a = dignos[0]
    if a["tipo"] == "shell":
        titulo = "Duende: novedades en la terminal"
    elif a["tipo"] == "terminado":
        titulo = "Duende: ha terminado" if a["codigo"] == 0 else "Duende: ha fallado"
    else:
        titulo = f"Duende: ha salido «{a['patron']}»"
    texto = resumen(a) + (f" (y {len(dignos) - 1} más)" if len(dignos) > 1 else "")
    return titulo, texto
