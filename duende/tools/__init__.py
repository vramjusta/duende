"""Registro de herramientas. El orden y los esquemas son los mismos en el CLI y en el entrenamiento."""
from __future__ import annotations

from .base import Contexto, Herramienta, Resultado
from . import archivos, terminal, shells, web, escritorio, navegador, varios, agentes

TODAS: list[Herramienta] = [
    *archivos.HERRAMIENTAS,
    *terminal.HERRAMIENTAS,
    *shells.HERRAMIENTAS,
    *web.HERRAMIENTAS,
    *escritorio.HERRAMIENTAS,
    *navegador.HERRAMIENTAS,
    *varios.HERRAMIENTAS,
    *agentes.HERRAMIENTAS,   # al final: no cambia el orden de las de siempre (entrenamiento)
]
POR_NOMBRE = {h.nombre: h for h in TODAS}


def esquemas(excluir: set[str] | None = None) -> list[dict]:
    excluir = excluir or set()
    return [h.esquema() for h in TODAS if h.nombre not in excluir]


__all__ = ["Contexto", "Herramienta", "Resultado", "TODAS", "POR_NOMBRE", "esquemas"]
