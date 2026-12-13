"""Conversaciones guardadas de la terminal (/conversaciones y /seguir).

Se guardan en ~/.duende/conversaciones/<id>.json (eventos para pintar + mensajes del modelo).
"""
from __future__ import annotations

import time
import uuid
from pathlib import Path

from .agente import Oyente
from .llm import Respuesta
from .sesiones import SESIONES_DIR, OyentePuente, SesionMovil
from .tools.base import Resultado


def nueva(cwd: Path) -> SesionMovil:
    return SesionMovil(uuid.uuid4().hex[:12], cwd=cwd, origen="pc")


def listar(maximo: int = 15) -> list[SesionMovil]:
    res = []
    for f in SESIONES_DIR.glob("*.json"):
        try:
            res.append(SesionMovil.cargar(f))
        except Exception:
            pass
    res.sort(key=lambda s: -s.actualizada)
    return res[:maximo]


def hace(t: float) -> str:
    d = time.time() - t
    if d < 90:
        return "ahora"
    if d < 3600:
        return f"hace {int(d // 60)} min"
    if d < 86400:
        return f"hace {int(d // 3600)} h"
    return f"hace {int(d // 86400)} días"


class Grabadora(Oyente):
    """Pinta en la pantalla y, a la vez, apunta los eventos en la conversación guardada."""

    def __init__(self, ui: Oyente, sesion: SesionMovil):
        self.ui = ui
        self.apuntar = OyentePuente(sesion)
        self._guardado = 0.0

    @property
    def sesion(self) -> SesionMovil:
        return self.apuntar.s

    def cambiar(self, sesion: SesionMovil):
        self.apuntar = OyentePuente(sesion)

    def _guardar_a_ratos(self):
        # que no se pierda nada si se cierra la terminal de golpe
        if time.time() - self._guardado > 2 and self.sesion.agente is not None:
            self._guardado = time.time()
            try:
                self.sesion.guardar()
            except Exception:
                pass

    def inicio_paso(self, n):
        self.ui.inicio_paso(n); self.apuntar.inicio_paso(n)

    def pensamiento(self, trozo):
        self.ui.pensamiento(trozo); self.apuntar.pensamiento(trozo)

    def texto(self, trozo):
        self.ui.texto(trozo); self.apuntar.texto(trozo)

    def preparando_herramienta(self, nombre):
        self.ui.preparando_herramienta(nombre); self.apuntar.preparando_herramienta(nombre)

    def fin_respuesta(self, r: Respuesta):
        self.ui.fin_respuesta(r); self.apuntar.fin_respuesta(r); self._guardar_a_ratos()

    def herramienta_inicio(self, nombre, args, resumen):
        self.ui.herramienta_inicio(nombre, args, resumen); self.apuntar.herramienta_inicio(nombre, args, resumen)

    def herramienta_fin(self, nombre, args, res: Resultado, segundos):
        self.ui.herramienta_fin(nombre, args, res, segundos); self.apuntar.herramienta_fin(nombre, args, res, segundos)
        self._guardar_a_ratos()

    def aviso(self, texto):
        self.ui.aviso(texto); self.apuntar.aviso(texto)

    def compactando(self):
        self.ui.compactando(); self.apuntar.compactando()

    def notas_leidas(self, ids):
        self.ui.notas_leidas(ids); self.apuntar.notas_leidas(ids)

    def aviso_fondo(self, avisos):
        self.ui.aviso_fondo(avisos); self.apuntar.aviso_fondo(avisos)
