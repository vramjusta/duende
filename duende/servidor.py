"""Arranca llama-server con el modelo y vigila la memoria de la gráfica.

El reparto (qué va a la gráfica y qué a la RAM) lo hace llama.cpp solo con `--fit`: mira cuánta memoria libre hay
en ESTE ordenador y mete en la gráfica todo lo que cabe dejando un margen. Así vale igual para una gráfica de 6 GB
que para una de 24 GB, o para un PC sin gráfica.
"""
from __future__ import annotations

import os
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

import httpx

from . import config

PUERTO_DEFECTO = 8094


@dataclass
class Perfil:
    nombre: str
    margen_extra_mb: int    # memoria de la gráfica que se deja libre además del margen de los ajustes
    contexto_factor: float  # 1 = el contexto de los ajustes; 0.5 = la mitad
    descripcion: str = ""


# «auto» es el normal. Los otros son para cuando algo no va bien (/perfil NOMBRE).
PERFILES = [
    Perfil("auto", 0, 1.0, "todo lo que quepa en la gráfica, con margen"),
    Perfil("ahorro", 1536, 0.5, "deja más gráfica libre (si usas otros programas a la vez) y la mitad de contexto"),
    Perfil("minimo", 0, 0.25, "contexto pequeño, para equipos muy justos"),
]


def perfiles_de(gguf: str = "") -> list[Perfil]:
    return PERFILES


def elegir_perfil(forzar: str | None = None) -> Perfil:
    return next((p for p in PERFILES if p.nombre == forzar), PERFILES[0])


def atar_a_este_proceso(pid: int) -> None:
    """Windows: mete el servidor en un 'job' que muere con Duende (aunque se cierre la ventana o se mate)."""
    if os.name != "nt":
        return
    try:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)

        class IO(ctypes.Structure):
            _fields_ = [(n, ctypes.c_ulonglong) for n in ("r", "w", "o", "rb", "wb", "ob")]

        class BASIC(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                        ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD)]

        class EXT(ctypes.Structure):
            _fields_ = [("Basic", BASIC), ("Io", IO), ("ProcessMemoryLimit", ctypes.c_size_t),
                        ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                        ("PeakJobMemoryUsed", ctypes.c_size_t)]

        k32.CreateJobObjectW.restype = wintypes.HANDLE
        k32.OpenProcess.restype = wintypes.HANDLE
        job = k32.CreateJobObjectW(None, None)
        info = EXT()
        info.Basic.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        k32.SetInformationJobObject(wintypes.HANDLE(job), 9, ctypes.byref(info), ctypes.sizeof(info))
        h = k32.OpenProcess(0x0100 | 0x0001, False, pid)  # SET_QUOTA | TERMINATE
        k32.AssignProcessToJobObject(wintypes.HANDLE(job), wintypes.HANDLE(h))
        atar_a_este_proceso._jobs = getattr(atar_a_este_proceso, "_jobs", []) + [job]  # que no se cierre el handle
    except Exception:
        pass


def vram_graficas() -> list[tuple[int, int]]:
    """(usada, total) en MB de cada gráfica NVIDIA ([] si no hay NVIDIA: en AMD e Intel no se mide)."""
    try:
        p = subprocess.run(["nvidia-smi", "--query-gpu=memory.used,memory.total", "--format=csv,noheader,nounits"],
                           capture_output=True, text=True, timeout=5,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        res = []
        for linea in p.stdout.strip().splitlines():
            usada, total = (int(float(x)) for x in linea.split(","))
            res.append((usada, total))
        return res
    except Exception:
        return []


def vram_usada_mb() -> Optional[int]:
    """Memoria usada entre todas las gráficas NVIDIA (None si no hay)."""
    g = vram_graficas()
    return sum(u for u, _ in g) if g else None


def limites_mb(limite_ajustes: int, graficas: list[tuple[int, int]]) -> list[int]:
    """El límite del vigilante para cada gráfica. Con una sola, el de los ajustes; con varias, el 95 % de cada una
    (una de 8 GB y otra de 22 GB no pueden tener el mismo límite)."""
    if len(graficas) == 1 and limite_ajustes:
        return [limite_ajustes]
    return [int(t * 0.95) for _, t in graficas]


class Servidor:
    def __init__(self, aj: config.Ajustes, al_aviso: Callable[[str], None] | None = None):
        self.aj = aj
        self.proceso: Optional[subprocess.Popen] = None
        self.al_aviso = al_aviso or (lambda t: None)
        self.perfil: Optional[Perfil] = None
        self.contexto = aj.contexto
        self.base_mb = 0
        self.pico_mb = 0
        self._vigilar = False
        self.puerto = int(self.aj.url.rsplit(":", 1)[1].split("/")[0]) if ":" in self.aj.url else PUERTO_DEFECTO

    def vivo(self) -> bool:
        try:
            return httpx.get(f"http://127.0.0.1:{self.puerto}/health", timeout=2).status_code == 200
        except Exception:
            return False

    def argumentos(self, p: Perfil) -> list[str]:
        m = config.muestreo(self.aj)
        margen = max(256, int(self.aj.margen_grafica_mb) + p.margen_extra_mb)
        a = [config.llama_server_de(self.aj), "-m", self.aj.gguf, "--alias", self.aj.modelo,
             "--host", "127.0.0.1", "--port", str(self.puerto),
             # el reparto gráfica/RAM lo calcula llama.cpp para este equipo
             "--fit", "on", "--fit-target", str(margen), "--fit-ctx", str(self.contexto),
             "-c", str(self.contexto), "--parallel", "1",
             "-t", str(max(2, (os.cpu_count() or 8) - 2)),
             "--flash-attn", "auto", "--cache-type-k", "q8_0", "--cache-type-v", "q8_0",
             "--jinja", "--reasoning-format", "deepseek",
             "--reasoning-budget", "8000", "--reasoning-budget-message", " Okay, I have thought enough. Time to answer.",
             "--temp", str(m["temperatura"]), "--top-p", str(m["top_p"]), "--top-k", str(m["top_k"]), "--min-p", "0",
             "--no-webui",
             # 10 min sin uso -> suelta la memoria; se recarga solo al volver a escribir
             "--sleep-idle-seconds", "600"]
        mmproj = config.mmproj_de(self.aj)
        if mmproj and Path(mmproj).exists():
            # la visión en la CPU: así no le quita sitio al modelo en la gráfica
            a += ["--mmproj", mmproj, "--no-mmproj-offload"]
        lora = config.lora_de(self.aj)
        if lora and Path(lora).exists():
            a += ["--lora", lora]
        plantilla = config.plantilla_de(self.aj)
        if plantilla:
            a += ["--chat-template-file", plantilla]
        return a

    def arrancar(self, perfil: str | None = None, esperar: Callable[[str], None] | None = None) -> bool:
        if self.vivo():
            return True
        if not self.aj.llama_server or not Path(self.aj.llama_server).exists() or not self.aj.gguf \
                or not Path(self.aj.gguf).exists():
            self.al_aviso("Falta llama.cpp o el modelo. Ejecuta `duende instalar` (mira tu equipo y baja lo que le va).\n"
                          f"  llama-server: {self.aj.llama_server or '(sin poner)'}\n  modelo: {self.aj.gguf or '(sin poner)'}")
            return False
        self.perfil = elegir_perfil(perfil)
        self.contexto = max(8192, int(self.aj.contexto * self.perfil.contexto_factor))
        self.base_mb = vram_usada_mb() or 0
        config.LOGS.mkdir(parents=True, exist_ok=True)
        log = open(config.LOGS / "servidor.log", "wb")
        self.proceso = subprocess.Popen(self.argumentos(self.perfil), stdout=log, stderr=subprocess.STDOUT,
                                        stdin=subprocess.DEVNULL,
                                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        atar_a_este_proceso(self.proceso.pid)
        self._vigilar = bool(self.aj.vram_limite_mb)
        if self._vigilar:
            threading.Thread(target=self._vigilante, daemon=True).start()
        inicio = time.time()
        while time.time() - inicio < 600:
            if self.proceso.poll() is not None:
                cola = (config.LOGS / "servidor.log").read_text(encoding="utf-8", errors="replace")[-1500:]
                self.al_aviso("El servidor del modelo se cerró al arrancar:\n" + cola)
                return False
            if self.vivo():
                return True
            if esperar:
                esperar(f"cargando modelo ({int(time.time() - inicio)} s)")
            time.sleep(0.5)
        self.al_aviso("El modelo tarda demasiado en cargar (más de 10 min). Mira ~/.duende/logs/servidor.log")
        return False

    def _vigilante(self):
        """Si la gráfica se llena del todo, algunos portátiles se cuelgan: por encima del límite, se apaga."""
        while self._vigilar and self.proceso and self.proceso.poll() is None:
            graficas = vram_graficas()
            if graficas:
                self.pico_mb = max(self.pico_mb, sum(u for u, _ in graficas))
                for i, ((usada, _), limite) in enumerate(zip(graficas, limites_mb(self.aj.vram_limite_mb, graficas))):
                    if usada > limite:
                        self.parar()
                        cual = f"la gráfica {i}" if len(graficas) > 1 else "la gráfica"
                        self.al_aviso(f"VIGILANTE: {cual} llegó a {usada} MB (límite {limite}). "
                                      f"He apagado el modelo para que no se cuelgue el PC. Cierra programas que usen la "
                                      f"gráfica (juegos, editores de vídeo…) o usa /perfil ahorro.")
                        return
            time.sleep(1)

    def parar(self):
        self._vigilar = False
        if self.proceso and self.proceso.poll() is None:
            try:
                import psutil
                psutil.Process(self.proceso.pid).kill()
            except Exception:
                self.proceso.kill()
        self.proceso = None
