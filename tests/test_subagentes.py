"""La herramienta agent: un subagente con la conversación limpia hace la tarea y solo vuelve su informe."""
import json
from pathlib import Path


def _montar(guion):
    """guion(mensajes, nombres_herramientas) -> Respuesta. Devuelve (agente, lista de llamadas al modelo)."""
    from duende import config
    from duende.agente import Agente
    from duende.tools import Contexto

    llamadas = []

    class ClienteFalso:
        def chat(self, mensajes, herramientas, **k):
            nombres = [h["function"]["name"] for h in herramientas]
            llamadas.append((mensajes[0]["content"], [m for m in mensajes if m["role"] == "user"][0]["content"], nombres))
            return guion(mensajes, nombres)

    aj = config.Ajustes()
    aj.contexto = 131072
    ctx = Contexto(cwd=Path("."), plataforma="windows", modo="libre")
    return Agente(ClienteFalso(), aj, ctx, sistema="sistema principal"), llamadas


def _r(contenido="", llamada=None):
    from duende.llm import Respuesta
    r = Respuesta(contenido=contenido)
    if llamada:
        r.llamadas = [{"id": llamada[0], "name": llamada[1], "arguments": json.dumps(llamada[2])}]
    return r


def test_subagente_hace_la_tarea_y_devuelve_informe(tmp_path):
    (tmp_path / "secreto.txt").write_text("la clave es 42", encoding="utf-8")

    def guion(mensajes, nombres):
        es_sub = "# Eres un subagente" in mensajes[0]["content"]
        hay_tool = any(m["role"] == "tool" for m in mensajes)
        if es_sub:
            if not hay_tool:
                return _r(llamada=("s1", "read_file", {"path": str(tmp_path / "secreto.txt")}))
            return _r("INFORME: el archivo dice 42")
        if not hay_tool:
            return _r(llamada=("p1", "agent", {"description": "leer secreto", "prompt": "lee secreto.txt y dime qué pone"}))
        return _r("Pone 42.")

    ag, llamadas = _montar(guion)
    final = ag.turno("¿qué pone en secreto.txt?")
    assert final == "Pone 42."
    # el principal tiene agent; el subagente no tiene ni agent ni ask_user, pero sí el resto
    assert "agent" in llamadas[0][2]
    subs = [c for c in llamadas if "# Eres un subagente" in c[0]]
    assert subs and all("agent" not in c[2] and "ask_user" not in c[2] and "read_file" in c[2] for c in subs)
    # el subagente no ve la conversación principal: su primer mensaje de usuario es el prompt
    assert subs[0][1] == "lee secreto.txt y dime qué pone"
    # al principal le llega solo el informe, y vuelve a ser el agente del contexto
    resultado = [m["content"] for m in ag.mensajes if m["role"] == "tool"][0]
    assert "INFORME: el archivo dice 42" in resultado and "la clave es 42" not in resultado
    assert ag.ctx.datos["agente"] is ag


def test_subagente_sin_informe_es_error():
    def guion(mensajes, nombres):
        es_sub = "# Eres un subagente" in mensajes[0]["content"]
        if es_sub:
            return _r("")
        if not any(m["role"] == "tool" for m in mensajes):
            return _r(llamada=("p1", "agent", {"prompt": "algo"}))
        return _r("vale")

    ag, _ = _montar(guion)
    ag.turno("hazlo")
    resultado = [m["content"] for m in ag.mensajes if m["role"] == "tool"][0]
    assert "sin informe" in resultado
