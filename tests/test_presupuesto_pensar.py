"""Pensar menos en tareas normales: más al planear (primer paso, tras un fallo o atasco), poco al seguir."""
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def test_presupuesto_por_paso():
    from duende.agente import Agente, EstadoTurno
    from duende.config import Ajustes
    aj = Ajustes()
    yo = SimpleNamespace(aj=aj)
    est = EstadoTurno(pasos=1)
    assert Agente._presupuesto(yo, est) == 2048, "primer paso: planear"
    est.pasos = 5
    assert Agente._presupuesto(yo, est) == 768, "la tarea va bien: poco"
    est.errores_seguidos = 1
    assert Agente._presupuesto(yo, est) == 2048, "acaba de fallar algo: margen para cambiar de plan"
    est.errores_seguidos, est.sin_avance = 0, 2
    assert Agente._presupuesto(yo, est) == 2048, "atascado: también"
    aj.pensar_auto = False
    est.sin_avance = 0
    assert Agente._presupuesto(yo, est) == 4096, "«pensar siempre»: el límite de siempre"
    aj.pensar_auto, aj.presupuesto_pensar = True, 1000
    assert Agente._presupuesto(yo, EstadoTurno(pasos=1)) == 1000, "nunca más que el máximo general"
