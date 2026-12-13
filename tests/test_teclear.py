"""Arreglos del control del PC (2026-12-08), lo que se puede probar sin tocar el escritorio:
la comprobación de lo tecleado, los parámetros nuevos (append, times) y los avisos al modelo."""
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))


def test_comprobar_tecleo_avisa_si_el_programa_lo_cambia(monkeypatch):
    from duende.tools import escritorio, uia
    monkeypatch.setattr(escritorio.time, "sleep", lambda s: None)
    monkeypatch.setattr(uia, "texto_enfocado", lambda: "otra cosa\r\nHola desde Duende\r")
    assert "tal cual" in escritorio._comprobar_tecleo("Hola desde Duende")
    assert "tal cual" in escritorio._comprobar_tecleo("cosa\nHola"), "saltos de línea \\r / \\n dan igual"
    monkeypatch.setattr(uia, "texto_enfocado", lambda: "Hola sssde eeeeee")
    aviso = escritorio._comprobar_tecleo("Hola desde Duende")
    assert "NO se ha quedado con el texto exacto" in aviso and "Hola sssde eeeeee" in aviso and "element" in aviso
    monkeypatch.setattr(uia, "texto_enfocado", lambda: None)   # programas que no lo cuentan: no se dice nada
    assert escritorio._comprobar_tecleo("Hola") == ""
    assert escritorio._comprobar_tecleo("   ") == ""


def test_computer_explica_sustituir_vaciar_y_repetir():
    from duende.tools.escritorio import Ordenador
    o = Ordenador()
    props = o.parametros["properties"]
    assert props["append"]["type"] == "boolean" and props["times"]["type"] == "integer"
    assert "REPLACES" in o.descripcion and "text=''" in o.descripcion and "times=N" in o.descripcion


def test_documento_cuenta_como_elemento_escribible():
    from duende.tools import uia
    assert uia.TIPOS[50030] == "documento"


def test_ventana_se_encuentra_en_los_dos_idiomas_y_con_el_titulo_viejo():
    from duende.tools.ventana import _variantes
    assert _variantes("bloc de notas")[:2] == ["bloc de notas", "notepad"]
    assert "calculator" in _variantes("calculadora")
    v = _variantes("untitled - notepad")
    assert v[0] == "untitled - notepad" and v[1] == "notepad", "tras guardar el título cambia: vale el programa"
    assert "sin título" in v
    assert _variantes("chrome") == ["chrome"]
