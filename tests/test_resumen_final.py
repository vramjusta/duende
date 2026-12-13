"""Cuando Duende se para (por no avanzar o por el límite de pasos), explica qué pasa en vez de cortarse callado."""
from pathlib import Path


def _agente(respuestas_herramienta, max_pasos=80):
    from duende import config
    from duende.agente import Agente
    from duende.llm import Respuesta
    from duende.tools import Contexto

    class ClienteFalso:
        def __init__(self):
            self.llamadas = []   # (sin_usar_herramientas, último mensaje de usuario)

        def chat(self, mensajes, herramientas, **k):
            ultimo = [m.get("content") for m in mensajes if m["role"] == "user"][-1]
            self.llamadas.append((k.get("sin_usar_herramientas", False), ultimo))
            r = Respuesta()
            if k.get("sin_usar_herramientas"):
                r.contenido = "RESUMEN: no he podido, pasa esto."
            else:
                r.llamadas = [respuestas_herramienta(len(self.llamadas))]
            return r

    aj = config.Ajustes()
    aj.contexto = 131072
    aj.max_pasos = max_pasos
    cli = ClienteFalso()
    return Agente(cli, aj, Contexto(cwd=Path("."), plataforma="windows"), sistema="prueba"), cli


def test_atascado_para_y_explica():
    # siempre la misma llamada que falla (una herramienta que no existe)
    ag, cli = _agente(lambda n: {"id": f"c{n}", "name": "no_existe", "arguments": "{}"})
    final = ag.turno("haz algo")
    assert final == "RESUMEN: no he podido, pasa esto."
    assert cli.llamadas[-1][0] is True                       # la última, sin poder usar herramientas
    assert "[Sistema] Llevas muchos pasos sin avanzar" in cli.llamadas[-1][1]
    assert sum(1 for s, _ in cli.llamadas if s) == 1
    assert len(cli.llamadas) < 15                            # lo para pronto, no a los 80 pasos
    assert ag.mensajes[-1] == {"role": "assistant", "content": final}


def test_limite_de_pasos_explica():
    # cada paso es distinto (avanza), pero no acaba nunca
    ag, cli = _agente(lambda n: {"id": f"c{n}", "name": "todo",
                                 "arguments": '{"items": [{"text": "paso %d", "status": "pending"}]}' % n},
                      max_pasos=5)
    final = ag.turno("haz algo largo")
    assert final == "RESUMEN: no he podido, pasa esto."
    assert len(cli.llamadas) == 6                            # 5 pasos + el resumen
    assert "límite de 5 pasos" in cli.llamadas[-1][1]


def test_llm_pide_tool_choice_none(monkeypatch):
    """El resumen manda las mismas herramientas (para no releer el contexto) con tool_choice «none»."""
    from duende.llm import Cliente
    enviado = {}

    class Corte(Exception):
        pass

    def falso_stream(self, metodo, url, json=None, **k):
        enviado.update(json)
        raise Corte()

    import httpx
    monkeypatch.setattr(httpx.Client, "stream", falso_stream)
    c = Cliente("http://127.0.0.1:1/v1", "duende")
    try:
        c.chat([{"role": "user", "content": "x"}], [{"type": "function", "function": {"name": "a"}}],
               sin_usar_herramientas=True)
    except Exception:
        pass
    assert enviado.get("tool_choice") == "none"
    assert enviado.get("tools") and "parallel_tool_calls" not in enviado
