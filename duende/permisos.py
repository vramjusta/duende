"""Copias de seguridad antes de cada cambio para poder deshacer (/deshacer)."""
from __future__ import annotations

import json
import shutil
import time
from pathlib import Path


class Copias:
    def __init__(self, carpeta: Path):
        self.carpeta = carpeta
        self.carpeta.mkdir(parents=True, exist_ok=True)
        self.indice = self.carpeta / "indice.jsonl"
        self.pila: list[dict] = []
        # la pila sobrevive a reinicios (cada conversación puede usar una carpeta fija)
        if self.indice.exists():
            try:
                for linea in self.indice.read_text(encoding="utf-8").splitlines():
                    if linea.strip():
                        e = json.loads(linea)
                        if e.get("deshecho"):
                            if self.pila:
                                self.pila.pop()
                        else:
                            self.pila.append(e)
            except Exception:
                self.pila = []

    def guardar(self, ruta: Path) -> None:
        destino = self.carpeta / f"{int(time.time() * 1000)}_{ruta.name}"
        try:
            shutil.copy2(ruta, destino)
        except OSError:
            return
        self._apuntar({"ruta": str(ruta), "copia": str(destino), "nuevo": False})

    def guardar_nuevo(self, ruta: Path) -> None:
        self._apuntar({"ruta": str(ruta), "copia": None, "nuevo": True})

    def _apuntar(self, e: dict) -> None:
        e["t"] = time.time()
        self.pila.append(e)
        with open(self.indice, "a", encoding="utf-8") as f:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")

    def cambios(self) -> list[dict]:
        """Archivos tocados en esta conversación (el último cambio de cada uno primero)."""
        vistos, res = set(), []
        for e in reversed(self.pila):
            if e["ruta"] not in vistos:
                vistos.add(e["ruta"])
                res.append({"ruta": e["ruta"], "nuevo": any(x["ruta"] == e["ruta"] and x["nuevo"] for x in self.pila),
                            "t": e.get("t", 0), "veces": sum(1 for x in self.pila if x["ruta"] == e["ruta"])})
        return res

    def volver_a(self, longitud: int) -> list[str]:
        """Deshace cambios hasta que la pila tenga esta longitud (para rebobinar una conversación)."""
        hechos = []
        while len(self.pila) > max(0, longitud):
            hechos.append(self.deshacer())
        return hechos

    def deshacer(self) -> str:
        if not self.pila:
            return "No hay cambios que deshacer en esta sesión."
        e = self.pila.pop()
        try:
            with open(self.indice, "a", encoding="utf-8") as f:
                f.write(json.dumps({"deshecho": True, "t": time.time()}) + "\n")
        except OSError:
            pass
        ruta = Path(e["ruta"])
        if e["nuevo"]:
            if ruta.exists():
                ruta.unlink()
            return f"Borrado {ruta} (lo había creado Duende)."
        shutil.copy2(e["copia"], ruta)
        return f"Restaurado {ruta} a como estaba antes del último cambio."
