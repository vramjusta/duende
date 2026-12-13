"""Cliente en streaming para llama-server (API compatible con OpenAI)."""
from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Optional

import httpx


@dataclass
class Respuesta:
    contenido: str = ""
    razonamiento: str = ""
    llamadas: list[dict] = field(default_factory=list)   # [{id, name, arguments(str)}]
    fin: str = ""
    tokens_prompt: int = 0
    tokens_salida: int = 0
    velocidad: float = 0.0          # tokens/s de generación
    velocidad_lectura: float = 0.0  # tokens/s de lectura del prompt
    segundos: float = 0.0
    cancelada: bool = False


class ErrorModelo(Exception):
    pass


class Cliente:
    def __init__(self, url: str, modelo: str, extra: dict | None = None):
        self.url = url.rstrip("/")
        self.modelo = modelo
        self.extra = extra or {}   # campos extra por servidor (p. ej. vLLM no entiende thinking_budget_tokens)
        self.http = httpx.Client(timeout=httpx.Timeout(connect=10, read=600, write=60, pool=10))

    def disponible(self) -> bool:
        try:
            r = self.http.get(self.url.replace("/v1", "") + "/health", timeout=3)
            return r.status_code == 200
        except Exception:
            return False

    def modelo_cargado(self) -> str:
        """Ruta del GGUF que tiene cargado el llama-server ('' si no responde o no lo dice)."""
        try:
            r = self.http.get(self.url.replace("/v1", "") + "/props", timeout=2)
            return str(r.json().get("model_path") or "")
        except Exception:
            return ""

    def contar_tokens(self, texto: str) -> int:
        try:
            r = self.http.post(self.url.replace("/v1", "") + "/tokenize", json={"content": texto}, timeout=20)
            return len(r.json().get("tokens", []))
        except Exception:
            return len(texto) // 3

    def chat(self, mensajes: list[dict], herramientas: list[dict] | None, *, temperatura=0.6, top_p=0.95,
             top_k=20, max_tokens=16384, pensar=True, presence_penalty: float = 0.0, presupuesto_pensar: int | None = None,
             al_pensar: Optional[Callable[[str], None]] = None, al_texto: Optional[Callable[[str], None]] = None,
             al_herramienta: Optional[Callable[[str], None]] = None,
             cancelado: Optional[Callable[[], bool]] = None, sin_usar_herramientas: bool = False) -> Respuesta:
        cuerpo = {
            "model": self.modelo,
            "messages": mensajes,
            "stream": True,
            "stream_options": {"include_usage": True},
            "temperature": temperatura,
            "top_p": top_p,
            "top_k": top_k,
            "min_p": 0.0,
            "max_tokens": max_tokens,
            "chat_template_kwargs": {"enable_thinking": bool(pensar)},
        }
        if presence_penalty:   # Qwen lo recomienda (~1.5) para que no entre en bucles al razonar
            cuerpo["presence_penalty"] = float(presence_penalty)
        if herramientas:
            cuerpo["tools"] = herramientas
            cuerpo["parallel_tool_calls"] = True
            if sin_usar_herramientas:   # el resumen final: las mismas herramientas (no se relee todo) pero sin usarlas
                cuerpo["tool_choice"] = "none"
                cuerpo.pop("parallel_tool_calls")
        if pensar and presupuesto_pensar and not self.extra.get("sin_presupuesto"):
            cuerpo["thinking_budget_tokens"] = int(presupuesto_pensar)
        cuerpo.update(self.extra.get("cuerpo", {}))
        res = Respuesta()
        inicio = time.time()
        llamadas: dict[int, dict] = {}
        # Parar al momento: mientras el modelo lee el prompt (o una imagen) no llega ninguna línea y el bucle de abajo
        # no se entera de que han pulsado Parar. Un vigilante cierra la conexión en cuanto lo piden.
        http = httpx.Client(timeout=httpx.Timeout(connect=10, read=600, write=60, pool=10)) if cancelado else self.http
        fin_vigilante = threading.Event()
        if cancelado:
            def vigilar():
                while not fin_vigilante.wait(0.15):
                    if cancelado():
                        res.cancelada = True
                        try:
                            http.close()
                        except Exception:
                            pass
                        return
            threading.Thread(target=vigilar, daemon=True).start()
        try:
            with http.stream("POST", self.url + "/chat/completions", json=cuerpo) as r:
                if r.status_code != 200:
                    texto = r.read().decode("utf-8", "replace")
                    raise ErrorModelo(f"HTTP {r.status_code}: {texto[:600]}")
                for linea in r.iter_lines():
                    if cancelado and cancelado():
                        res.cancelada = True
                        break
                    if not linea.startswith("data:"):
                        continue
                    dato = linea[5:].strip()
                    if dato == "[DONE]":
                        break
                    try:
                        trozo = json.loads(dato)
                    except json.JSONDecodeError:
                        continue
                    if trozo.get("error"):
                        raise ErrorModelo(str(trozo["error"])[:600])
                    if trozo.get("usage"):
                        res.tokens_prompt = trozo["usage"].get("prompt_tokens", 0)
                        res.tokens_salida = trozo["usage"].get("completion_tokens", 0)
                    t = trozo.get("timings")
                    if t:
                        res.velocidad = t.get("predicted_per_second", 0) or 0
                        res.velocidad_lectura = t.get("prompt_per_second", 0) or 0
                    for op in trozo.get("choices") or []:
                        d = op.get("delta") or {}
                        pens = d.get("reasoning_content") or d.get("reasoning")
                        if pens:
                            res.razonamiento += pens
                            if al_pensar:
                                al_pensar(pens)
                        if d.get("content"):
                            res.contenido += d["content"]
                            if al_texto:
                                al_texto(d["content"])
                        for tc in d.get("tool_calls") or []:
                            i = tc.get("index", 0)
                            ll = llamadas.setdefault(i, {"id": "", "name": "", "arguments": ""})
                            if tc.get("id"):
                                ll["id"] = tc["id"]
                            f = tc.get("function") or {}
                            if f.get("name"):
                                ll["name"] += f["name"]
                                if al_herramienta:
                                    al_herramienta(ll["name"])
                            if f.get("arguments"):
                                ll["arguments"] += f["arguments"]
                        if op.get("finish_reason"):
                            res.fin = op["finish_reason"]
        except Exception as e:
            if not res.cancelada:   # si lo han parado, el corte de la conexión es lo esperado
                if isinstance(e, httpx.HTTPError):
                    raise ErrorModelo(f"No hay conexión con el modelo ({e.__class__.__name__}: {e})") from e
                raise
        finally:
            fin_vigilante.set()
            if http is not self.http:
                try:
                    http.close()
                except Exception:
                    pass
        if res.cancelada:
            llamadas = {k: v for k, v in llamadas.items() if v.get("name")}
        res.llamadas = [llamadas[k] for k in sorted(llamadas)]
        for n, ll in enumerate(res.llamadas):
            if not ll["id"]:
                ll["id"] = f"call_{int(time.time() * 1000)}_{n}"
        res.segundos = time.time() - inicio
        if not res.velocidad and res.tokens_salida and res.segundos:
            res.velocidad = res.tokens_salida / res.segundos
        return res
