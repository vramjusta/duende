"""Subagentes, como el Agent/Task de Claude Code: un Duende nuevo, con la conversación limpia, hace una tarea
con sus herramientas y solo devuelve su informe final. Así una búsqueda larga o una exploración de mucho código
no llena el contexto de la conversación principal.

Con un solo llama-server (--parallel 1) no van de verdad a la vez: si se piden varios en el mismo paso, se hacen
uno detrás de otro. Un subagente no puede lanzar otros ni preguntar al usuario."""
from __future__ import annotations

import dataclasses
import time

from .base import Contexto, Herramienta, Resultado

# lo que un subagente no tiene: no se lanza a sí mismo ni interrumpe al usuario
SIN_SUBAGENTE = {"agent", "ask_user"}

NOTA_SUBAGENTE = """

# Eres un subagente
Te ha lanzado el Duende principal para UNA tarea concreta (abajo, en el mensaje del usuario). El usuario no te ve
ni puede contestarte: no le hagas preguntas. Trabaja con tus herramientas hasta acabarla y termina con un informe
para el Duende principal: lo que has encontrado o hecho, rutas de archivos, comandos y datos exactos, y lo que no
hayas podido averiguar. Solo ese último mensaje le llega, así que pon ahí todo lo importante, sin relleno."""


class _OyenteSub:
    """Lo que hace el subagente se ve en la conversación principal como avisos cortos («↳ …»)."""

    def __init__(self, padre, etiqueta: str):
        self.padre = padre
        self.etiqueta = etiqueta

    def herramienta_inicio(self, nombre, args, resumen):
        r = (resumen or "").replace("\n", " ")
        self.padre.aviso(f"↳ [{self.etiqueta}] {nombre}" + (f": {r[:90]}" if r else ""))

    def aviso(self, texto):
        self.padre.aviso(f"↳ [{self.etiqueta}] {texto}")

    def __getattr__(self, _):   # el resto de eventos (texto, pensamiento, pasos...) no se enseñan
        return lambda *a, **k: None


class Agent(Herramienta):
    nombre = "agent"
    descripcion = (
        "Launch a sub-agent (a fresh Duende with a clean conversation and your same tools, except agent and ask_user) "
        "to do one self-contained task and return only its final report. Use it for jobs that need many steps or "
        "would fill your context with output you will not need afterwards: searching a big codebase, researching "
        "something on the web across several pages, reading many files to answer one question, trying a long fix "
        "in isolation. Do NOT use it for simple things you can do in one or two tool calls. The sub-agent does not "
        "see this conversation: the prompt must contain everything it needs (goal, paths, what you already know, "
        "what to return). Its report is not shown to the user: summarise what matters in your answer. Several "
        "agent calls in the same step run one after another, not at the same time."
    )
    parametros = {
        "type": "object",
        "properties": {
            "description": {"type": "string", "description": "Short label for the task (3-6 words), shown to the user."},
            "prompt": {"type": "string", "description": "The full task for the sub-agent, with all the context it needs and what its report must contain."},
        },
        "required": ["prompt"],
    }

    def resumen(self, args: dict) -> str:
        return args.get("description") or str(args.get("prompt", ""))[:80]

    def ejecutar(self, args: dict, ctx: Contexto) -> Resultado:
        from ..agente import Agente   # aquí y no arriba: agente.py importa el registro de herramientas

        padre = ctx.datos.get("agente")
        if padre is None:
            return Resultado("Error: no hay un agente principal desde el que lanzar el subagente.", error=True)
        if getattr(padre, "es_subagente", False):
            return Resultado("Error: un subagente no puede lanzar otros subagentes.", error=True)
        tarea = str(args.get("prompt", "")).strip()
        if not tarea:
            return Resultado("Error: el prompt del subagente está vacío.", error=True)
        etiqueta = (str(args.get("description") or "").strip() or tarea[:40])[:50]

        sistema = padre.mensajes[0]["content"] if padre.mensajes and padre.mensajes[0].get("role") == "system" else None
        # su propia lista de tareas; los procesos, el navegador y la cancelación (datos) se comparten con el principal
        ctx_sub = dataclasses.replace(ctx, todo=[])
        inicio = time.time()
        try:
            sub = Agente(padre.cliente, padre.aj, ctx_sub, _OyenteSub(padre.oyente, etiqueta),
                         excluir=set(padre.excluir) | SIN_SUBAGENTE, sistema=(sistema or "") + NOTA_SUBAGENTE)
            sub.es_subagente = True
            informe = sub.turno(tarea, pensar=padre.pensar_turno)
        finally:
            ctx.datos["agente"] = padre   # el Agente nuevo se apunta ahí al crearse: vuelve a ser el principal
        pasos = len(sub.registro)
        segundos = round(time.time() - inicio)
        if ctx.datos.get("cancelar"):
            return Resultado(f"Subagente «{etiqueta}» parado por el usuario tras {pasos} herramientas.", error=True)
        if not informe.strip():
            return Resultado(f"El subagente «{etiqueta}» terminó sin informe ({pasos} herramientas, {segundos} s). "
                             "Hazlo tú o lánzalo otra vez con un prompt más claro.", error=True)
        return Resultado(f"[Informe del subagente «{etiqueta}» · {pasos} herramientas · {segundos} s]\n{informe.strip()}")


HERRAMIENTAS = [Agent()]
