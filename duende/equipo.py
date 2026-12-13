"""Mira qué ordenador tienes (gráfica, memoria, disco) y elige el modelo y el llama.cpp que le van.

Nada está pensado para un PC concreto: todo sale de lo que se detecta aquí.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

from . import catalogo

_SIN_VENTANA = getattr(subprocess, "CREATE_NO_WINDOW", 0)


@dataclass
class Grafica:
    nombre: str
    marca: str               # nvidia | amd | intel | otra
    vram_mb: int             # memoria total de la gráfica
    usada_mb: int = 0        # la que ya usan otros programas (solo NVIDIA)
    capacidad: float = 0.0   # «compute capability» de NVIDIA (7.5 = RTX 20xx, 8.6 = RTX 30xx…)
    cuda: float = 0.0        # versión de CUDA más alta que admite el driver (NVIDIA)


@dataclass
class Equipo:
    sistema: str
    ram_mb: int
    nucleos: int
    graficas: list[Grafica] = field(default_factory=list)

    @property
    def grafica(self) -> Grafica | None:
        """La que se usa: la de más memoria (en portátiles, la dedicada y no la integrada)."""
        return max(self.graficas, key=lambda g: (g.marca == "nvidia", g.vram_mb), default=None)

    @property
    def nvidia(self) -> list[Grafica]:
        return [g for g in self.graficas if g.marca == "nvidia"]

    @property
    def vram_mb(self) -> int:
        """Memoria de gráfica que puede usar el modelo. Con varias NVIDIA (p. ej. la del portátil + una externa)
        llama.cpp reparte el modelo entre todas, así que se suman."""
        if len(self.nvidia) > 1:
            return sum(g.vram_mb for g in self.nvidia)
        g = self.grafica
        return g.vram_mb if g and g.marca != "otra" else 0


def _correr(args: list[str], timeout: float = 8) -> str:
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout, creationflags=_SIN_VENTANA,
                           encoding="utf-8", errors="replace")
        return p.stdout if p.returncode == 0 else ""
    except Exception:
        return ""


def ram_mb() -> int:
    try:
        import psutil
        return int(psutil.virtual_memory().total / 2 ** 20)
    except Exception:
        pass
    if os.name == "nt":
        import ctypes

        class M(ctypes.Structure):
            _fields_ = [("l", ctypes.c_ulong), ("carga", ctypes.c_ulong), ("total", ctypes.c_ulonglong),
                        ("libre", ctypes.c_ulonglong), ("a", ctypes.c_ulonglong), ("b", ctypes.c_ulonglong),
                        ("c", ctypes.c_ulonglong), ("d", ctypes.c_ulonglong), ("e", ctypes.c_ulonglong)]
        m = M()
        m.l = ctypes.sizeof(M)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
        return int(m.total / 2 ** 20)
    return 0


def graficas_nvidia() -> list[Grafica]:
    salida = _correr(["nvidia-smi", "--query-gpu=name,memory.total,memory.used,compute_cap",
                      "--format=csv,noheader,nounits"])
    if not salida:
        return []
    cuda = 0.0
    # «CUDA Version: 12.8» en drivers antiguos, «CUDA UMD Version: 13.5» en los nuevos
    m = re.search(r"CUDA (?:UMD )?Version:\s*([\d.]+)", _correr(["nvidia-smi"]))
    if m:
        try:
            cuda = float(m.group(1))
        except ValueError:
            pass
    res = []
    for linea in salida.strip().splitlines():
        partes = [p.strip() for p in linea.split(",")]
        if len(partes) < 4:
            continue
        try:
            res.append(Grafica(partes[0], "nvidia", int(float(partes[1])), int(float(partes[2])),
                               float(partes[3]), cuda))
        except ValueError:
            continue
    return res


def graficas_windows() -> list[Grafica]:
    """AMD, Intel y las demás: el nombre por WMI y la memoria por el registro (WMI se queda en 4 GB como mucho)."""
    if os.name != "nt":
        return []
    res = []
    try:
        import winreg
        clave = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, clave) as raiz:
            for i in range(64):
                try:
                    sub = winreg.EnumKey(raiz, i)
                except OSError:
                    break
                if not sub.isdigit():
                    continue
                try:
                    with winreg.OpenKey(raiz, sub) as k:
                        nombre = str(winreg.QueryValueEx(k, "DriverDesc")[0])
                        try:
                            memoria = int(winreg.QueryValueEx(k, "HardwareInformation.qwMemorySize")[0])
                        except OSError:
                            v = winreg.QueryValueEx(k, "HardwareInformation.MemorySize")[0]
                            memoria = int.from_bytes(v, "little") if isinstance(v, bytes) else int(v)
                except OSError:
                    continue
                n = nombre.lower()
                marca = ("nvidia" if "nvidia" in n else "amd" if ("amd" in n or "radeon" in n)
                         else "intel" if "intel" in n else "otra")
                if "microsoft basic" in n or "remote" in n or "virtual" in n:
                    continue
                res.append(Grafica(nombre, marca, memoria // 2 ** 20))
    except Exception:
        pass
    return res


def detectar() -> Equipo:
    nvidia = graficas_nvidia()
    otras = [g for g in graficas_windows() if g.marca != "nvidia"]
    sistema = "windows" if os.name == "nt" else sys.platform
    return Equipo(sistema, ram_mb(), os.cpu_count() or 4, nvidia + otras)


def disco_libre_gb(carpeta: Path) -> float:
    p = Path(carpeta)
    while not p.exists() and p.parent != p:
        p = p.parent
    try:
        return shutil.disk_usage(p).free / 2 ** 30
    except OSError:
        return 0.0


# ------------------------------------------------------------------ recomendar
@dataclass
class Recomendacion:
    modelo: catalogo.Modelo
    backend: str             # cuda-13.5 | cuda-12.4 | vulkan | cpu  (la versión de llama.cpp que se baja)
    contexto: int
    vram_limite_mb: int      # 0 = sin vigilante (solo se mide la VRAM en NVIDIA)
    motivos: list[str]


def backend_para(g: Grafica | None) -> str:
    if g is None or g.marca == "otra":
        return "cpu"
    if g.marca == "nvidia":
        # CUDA 13 ya no lleva las gráficas anteriores a las RTX 20 (capacidad 7.5); el driver tiene que admitirlo
        if g.capacidad >= 7.5 and g.cuda >= 13.0:
            return "cuda-13.5"
        if g.cuda >= 12.4:
            return "cuda-12.4"
        return "vulkan"
    return "vulkan"   # AMD e Intel: Vulkan funciona con el driver normal, sin instalar nada más


def recomendar(eq: Equipo, forzar: str = "") -> Recomendacion:
    g = eq.grafica
    if len(eq.nvidia) > 1:
        # varias NVIDIA: el llama.cpp tiene que valer para la más antigua
        g = min(eq.nvidia, key=lambda x: (x.capacidad, x.cuda))
    vram_gb = eq.vram_mb / 1024
    ram_gb = eq.ram_mb / 1024
    total = vram_gb + ram_gb
    nombres = " + ".join(x.nombre for x in eq.nvidia) if len(eq.nvidia) > 1 else (g.nombre if g else "ninguna")
    motivos = [f"memoria del PC {ram_gb:.0f} GB, gráfica {vram_gb:.0f} GB ({nombres})"]
    if forzar:
        modelo = catalogo.buscar(forzar)
        if modelo is None:
            raise ValueError(f"no conozco el modelo «{forzar}». Hay: " + ", ".join(catalogo.POR_ID))
        motivos.append("modelo elegido a mano")
    else:
        modelo = next((m for m in catalogo.MODELOS if total >= m.minimo_gb and ram_gb >= m.minimo_ram_gb),
                      catalogo.MODELOS[-1])
        motivos.append(f"entre todo tienes {total:.0f} GB: el más grande que cabe es {modelo.nombre}")
    backend = backend_para(g)
    contexto = modelo.contexto
    # con poca memoria, menos contexto: el contexto también ocupa (en la gráfica o en la RAM)
    if total < modelo.minimo_gb + 2 and contexto > 32768:
        contexto //= 2
        motivos.append(f"vas justo de memoria: contexto {contexto // 1024}k en vez de {modelo.contexto // 1024}k")
    # el vigilante: si una gráfica se llena del todo, algunos portátiles se cuelgan. Margen de ~5 %.
    # Con varias gráficas, el límite de cada una es el 95 % de la suya (esto es el de la más pequeña, para enseñarlo).
    limite = int(min(x.vram_mb for x in eq.nvidia) * 0.95) if eq.nvidia else 0
    return Recomendacion(modelo, backend, contexto, limite, motivos)
