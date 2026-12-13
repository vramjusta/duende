"""Rutas y ajustes de Duende. Todo lo que el usuario puede cambiar vive en ~/.duende/ajustes.json.

`duende instalar` rellena ese archivo según tu equipo (modelo, llama.cpp, contexto, límite de la gráfica).
"""
from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass, field, asdict
from pathlib import Path

from . import catalogo

HOME = Path(os.environ.get("DUENDE_HOME", Path.home() / ".duende"))
SESIONES = HOME / "sesiones"
COPIAS = HOME / "copias"
MEMORIA = HOME / "memoria.md"
HISTORIAL = HOME / "historial.txt"
AJUSTES = HOME / "ajustes.json"
LOGS = HOME / "logs"
MODELOS = HOME / "modelos"     # donde `duende instalar` deja los modelos (se puede cambiar con --carpeta)
LLAMA = HOME / "llama"         # donde deja llama.cpp

ES_WINDOWS = sys.platform == "win32"


@dataclass
class Ajustes:
    # Servidor del modelo (llama.cpp, API compatible con OpenAI)
    url: str = "http://127.0.0.1:8094/v1"
    modelo: str = "duende"
    contexto: int = 65536
    # Generación (si el modelo es del catálogo, se usan los valores que recomienda su autor)
    temperatura: float = 0.6
    top_p: float = 0.95
    top_k: int = 20
    presence_penalty: float = 0.0    # > 0 corta bucles en el razonamiento de algunos modelos (0 = no se envía)
    max_tokens: int = 16384          # por respuesta (pensamiento incluido)
    pensar: bool = True              # /rapido lo apaga
    pensar_auto: bool = True         # con pensar encendido: no pensar en saludos, gracias y charla corta
    avisos_fondo: bool = True        # notificación de Windows cuando acaba algo largo que lanzó en segundo plano
    avisos_pc: bool = True           # notificación de Windows si te necesita (permiso, pregunta) o acaba algo largo y no miras
    presupuesto_pensar: int = 4096   # tokens máximos de pensamiento por paso (con «pensar siempre»)
    # con pensar «auto»: más al planear (primer paso o tras un fallo), poco al seguir una tarea que ya va bien
    presupuesto_pensar_inicio: int = 2048
    presupuesto_pensar_paso: int = 768
    # Agente
    max_pasos: int = 80              # herramientas por petición antes de parar
    max_salida_herramienta: int = 24000  # caracteres que ve el modelo por resultado
    modo: str = "normal"             # normal = pregunta antes de lo peligroso; libre = nunca pregunta
    # Servidor local
    arrancar_servidor: bool = True
    llama_server: str = ""           # ruta de llama-server; `duende instalar` la pone
    gguf: str = ""                   # el modelo; `duende instalar` lo pone
    mmproj: str = ""                 # proyector de visión; vacío = un mmproj*.gguf en la carpeta del modelo
    lora: str = ""                   # adaptador LoRA (GGUF) opcional
    vram_limite_mb: int = 0          # el vigilante apaga el modelo por encima de esto (0 = sin vigilante)
    margen_grafica_mb: int = 1024    # memoria de la gráfica que llama.cpp deja libre al repartir el modelo
    proveedor: str = ""               # "nvidia" = modelos en la nube (proveedores.py); vacío = este PC
    extra: dict = field(default_factory=dict)

    @classmethod
    def cargar(cls) -> "Ajustes":
        HOME.mkdir(parents=True, exist_ok=True)
        a = cls()
        if AJUSTES.exists():
            try:
                datos = json.loads(AJUSTES.read_text(encoding="utf-8-sig"))
                for k, v in datos.items():
                    if hasattr(a, k):
                        setattr(a, k, v)
            except Exception:
                pass
        return a

    def guardar(self) -> None:
        HOME.mkdir(parents=True, exist_ok=True)
        AJUSTES.write_text(json.dumps(asdict(self), indent=2, ensure_ascii=False), encoding="utf-8")


def modelo_de(gguf: str) -> catalogo.Modelo | None:
    """El modelo del catálogo al que pertenece un archivo GGUF (por su nombre), o None si es otro."""
    n = Path(gguf or "").name.lower()
    for m in catalogo.MODELOS:
        if any(Path(a).name.lower() == n for a in m.archivos):
            return m
    return None


def es_qwen4(gguf: str) -> bool:
    n = Path(gguf or "").name.lower()
    return "qwen4" in n or "qwen-4" in n


def llama_server_de(aj: "Ajustes") -> str:
    return aj.llama_server


def muestreo(aj: "Ajustes") -> dict:
    """Temperatura, top_p, top_k y presence_penalty para el modelo cargado."""
    m = modelo_de(aj.gguf)
    if m and m.muestreo:
        return dict(m.muestreo)
    return dict(temperatura=aj.temperatura, top_p=aj.top_p, top_k=aj.top_k,
                presence_penalty=getattr(aj, "presence_penalty", 0.0))


def mmproj_de(aj: "Ajustes") -> str:
    """El proyector de visión: el de los ajustes, o un mmproj*.gguf en la misma carpeta que el modelo."""
    if aj.mmproj:
        return aj.mmproj
    if not aj.gguf:
        return ""
    otros = sorted(Path(aj.gguf).parent.glob("mmproj*.gguf"))
    return str(otros[0]) if otros else ""


def plantilla_de(aj: "Ajustes") -> str:
    """Plantilla de chat corregida para el modelo (duende/plantillas/), o "" para usar la del GGUF."""
    m = modelo_de(aj.gguf)
    nombre = m.plantilla if m else ("qwen4.jinja" if es_qwen4(aj.gguf) else "")
    if not nombre:
        return ""
    p = Path(__file__).resolve().parent / "plantillas" / nombre
    return str(p) if p.exists() else ""


def lora_de(aj: "Ajustes") -> str:
    return aj.lora


def guardar_extra(clave: str, valor) -> None:
    """Guarda una preferencia en ajustes.json → "extra", sin tocar lo demás (ni lo que venga de --gguf, etc.)."""
    HOME.mkdir(parents=True, exist_ok=True)
    try:
        datos = json.loads(AJUSTES.read_text(encoding="utf-8-sig")) if AJUSTES.exists() else {}
    except Exception:
        return   # mejor no guardar que pisar un ajustes.json que no se entiende
    datos.setdefault("extra", {})[clave] = valor
    AJUSTES.write_text(json.dumps(datos, indent=2, ensure_ascii=False), encoding="utf-8")


def carpetas_modelos() -> list[Path]:
    aj = Ajustes.cargar()
    extra = [Path(c) for c in aj.extra.get("carpetas_modelos", [])]
    return [MODELOS, *extra] + ([Path(aj.gguf).parent.parent] if aj.gguf else [])


def modelos_elegibles() -> list[tuple[str, str, str]]:
    """Los modelos del catálogo que ya están bajados: (nombre corto, descripción, ruta del GGUF)."""
    res = []
    for m in catalogo.MODELOS:
        for c in carpetas_modelos():
            ruta = c / m.id / Path(m.archivos[0]).name
            if ruta.exists():
                res.append((m.id, f"{m.nombre} · {m.descripcion}", str(ruta)))
                break
    return res


def nombre_modelo(gguf: str) -> str:
    """El nombre corto si es del catálogo; si no, el nombre del archivo."""
    m = modelo_de(gguf)
    if m:
        return m.id
    return Path(gguf).stem.split("-00001-of-")[0] if gguf else "?"


def buscar_modelo(texto: str) -> tuple[str, str, str] | None:
    """Lo que escribe el usuario («qwen4», «9b»…) → (nombre, descripción, ruta) de uno ya bajado, o None."""
    m = catalogo.buscar(texto)
    return next((x for x in modelos_elegibles() if m and x[0] == m.id), None)


def crear_cliente(aj: "Ajustes"):
    """El cliente del modelo: el llama-server de este PC o, con proveedor, la API en la nube con su clave."""
    from .llm import Cliente
    if aj.proveedor:
        from . import proveedores
        p = proveedores.PROVEEDORES[aj.proveedor]
        return Cliente(aj.url, aj.modelo, api_key=proveedores.clave(p))
    return Cliente(aj.url, aj.modelo)


def asegurar_carpetas() -> None:
    for p in (HOME, SESIONES, COPIAS, LOGS):
        p.mkdir(parents=True, exist_ok=True)
    if not MEMORIA.exists():
        MEMORIA.write_text(
            "# Memoria de Duende\n\n"
            "Cosas que Duende ha aprendido de ti. Puedes editar este archivo a mano.\n\n",
            encoding="utf-8",
        )
