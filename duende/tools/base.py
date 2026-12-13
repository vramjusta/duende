"""Base común de las herramientas: esquema, resultado y contexto de ejecución."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional


@dataclass
class Resultado:
    texto: str
    error: bool = False
    imagenes: list[str] = field(default_factory=list)   # data URLs (image/png;base64,...)
    vista: Optional[dict] = None                         # info extra para pintar en la UI (diff, etc.)


@dataclass
class Contexto:
    cwd: Path
    plataforma: str                      # "windows" | "linux"
    modo: str = "normal"                 # normal | libre
    confirmar: Optional[Callable[[str, str], bool]] = None   # (titulo, detalle) -> bool
    preguntar: Optional[Callable[[str, list[str]], str]] = None
    copias: Any = None                   # permisos.Copias
    todo: list = field(default_factory=list)
    sandbox: Optional[Path] = None       # si existe, no se puede escribir fuera
    vision: bool = True
    datos: dict = field(default_factory=dict)  # estado de herramientas (navegador, procesos...)

    def ruta(self, p: str) -> Path:
        p = os.path.expandvars(os.path.expanduser(str(p).strip().strip('"')))
        ruta = Path(p)
        if not ruta.is_absolute():
            ruta = self.cwd / ruta
        return ruta.resolve()

    def puede_escribir(self, ruta: Path) -> Optional[str]:
        if self.sandbox is None:
            return None
        try:
            ruta.resolve().relative_to(self.sandbox.resolve())
            return None
        except ValueError:
            return f"Sandbox: solo se puede escribir dentro de {self.sandbox}"


class Herramienta:
    nombre: str = ""
    descripcion: str = ""
    parametros: dict = {"type": "object", "properties": {}, "required": []}
    plataformas: tuple = ("windows", "linux")

    def esquema(self) -> dict:
        return {
            "type": "function",
            "function": {
                "name": self.nombre,
                "description": self.descripcion,
                "parameters": self.parametros,
            },
        }

    def peligro(self, args: dict, ctx: Contexto) -> Optional[str]:
        """Devuelve un motivo si hay que pedir confirmación en modo normal."""
        return None

    def resumen(self, args: dict) -> str:
        """Una línea corta para la UI."""
        for k in ("path", "command", "query", "url", "pattern", "action"):
            if k in args:
                return str(args[k])
        return ""

    def ejecutar(self, args: dict, ctx: Contexto) -> Resultado:  # pragma: no cover
        raise NotImplementedError


def recortar(texto: str, maximo: int) -> str:
    if len(texto) <= maximo:
        return texto
    mitad = maximo // 2
    quitados = len(texto) - maximo
    return (
        texto[:mitad]
        + f"\n\n[... {quitados} caracteres omitidos. Usa offset/limit, grep o filtra la salida para ver esa parte ...]\n\n"
        + texto[-mitad:]
    )
