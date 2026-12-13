"""Cliente en streaming para llama-server o cualquier API compatible con OpenAI (p. ej. NVIDIA build)."""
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
    espera: float = 0.0             # segundos hasta la primera palabra (leer el prompt + cola, en la nube)
    cancelada: bool = False


class ErrorModelo(Exception):
    pass


# Campos que solo entiende llama.cpp: si una API en la nube los rechaza, se reintenta sin ellos.
OPCIONALES = ("top_k", "min_p", "chat_template_kwargs", "thinking_budget_tokens", "parallel_tool_calls",
              "presence_penalty")


# esperas (s) entre reintentos cuando un servicio en la nube está saturado (503) o pide frenar (429)
ESPERAS = (3, 8, 15, 30)


class Cliente:
    def __init__(self, url: str, modelo: str, extra: dict | None = None, api_key: str = ""):
        self.url = url.rstrip("/")
        self.modelo = modelo
        self.extra = extra or {}   # campos extra por servidor (p. ej. vLLM no entiende thinking_budget_tokens)
        self.api_key = api_key     # con clave = un servicio en la nube (no llama-server en este PC)
        self.remoto = bool(api_key)
        self._sin_opcionales = False
        self.cabeceras = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self.http = httpx.Client(timeout=httpx.Timeout(connect=10, read=600, write=60, pool=10), headers=self.cabeceras)

    def disponible(self) -> bool:
        try:
            if self.remoto:
                return self.http.get(self.url + "/models", timeout=10).status_code == 200
            r = self.http.get(self.url.replace("/v1", "") + "/health", timeout=3)
            return r.status_code == 200
        except Exception:
            return False

    def modelo_cargado(self) -> str:
        """Ruta del GGUF que tiene cargado el llama-server ('' si no responde o no lo dice)."""
        if self.remoto:
            return ""
        try:
            r = self.http.get(self.url.replace("/v1", "") + "/props", timeout=2)
            return str(r.json().get("model_path") or "")
        except Exception:
            return ""

    def contar_tokens(self, texto: str) -> int:
        if self.remoto:
            return len(texto) // 3
        try:
            r = self.http.post(self.url.replace("/v1", "") + "/tokenize", json={"content": texto}, timeout=20)
            return len(r.json().get("tokens", []))
        except Exception:
            return len(texto) // 3

    def chat(self, mensajes: list[dict], herramientas: list[dict] | None, *, temperatura=0.6, top_p=0.95,
             top_k=20, max_tokens=16384, pensar=True, presence_penalty: float = 0.0, presupuesto_pensar: int | None = None,
             al_pensar: Optional[Callable[[str], None]] = None, al_texto: Optional[Callable[[str], None]] = None,
             al_herramienta: Optional[Callable[[str], None]] = None,
             cancelado: Optional[Callable[[], bool]] = None, sin_usar_herramientas: bool = False,
             _intento: int = 0) -> Respuesta:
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
        if self._sin_opcionales:
            for k in OPCIONALES:
                cuerpo.pop(k, None)
        res = Respuesta()
        inicio = time.time()
        primero = 0.0   # cuándo llegó lo primero que escribe el modelo
        llamadas: dict[int, dict] = {}
        # Parar al momento: mientras el modelo lee el prompt (o una imagen) no llega ninguna línea y el bucle de abajo
        # no se entera de que han pulsado Parar. Un vigilante cierra la conexión en cuanto lo piden.
        http = httpx.Client(timeout=httpx.Timeout(connect=10, read=600, write=60, pool=10),
                            headers=self.cabeceras) if cancelado else self.http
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
                if r.status_code in (400, 422) and self.remoto and not self._sin_opcionales \
                        and any(k in cuerpo for k in OPCIONALES):
                    # una API en la nube que no entiende los campos de llama.cpp: otra vez sin ellos
                    r.read()
                    self._sin_opcionales = True
                    fin_vigilante.set()
                    return self.chat(mensajes, herramientas, temperatura=temperatura, top_p=top_p, top_k=top_k,
                                     max_tokens=max_tokens, pensar=pensar, presence_penalty=presence_penalty,
                                     presupuesto_pensar=presupuesto_pensar, al_pensar=al_pensar, al_texto=al_texto,
                                     al_herramienta=al_herramienta, cancelado=cancelado,
                                     sin_usar_herramientas=sin_usar_herramientas)
                if r.status_code in (429, 502, 503, 504) and self.remoto and _intento < len(ESPERAS):
                    # servicio gratis saturado o límite por minuto: esperar y volver a probar
                    r.read()
                    fin_vigilante.set()
                    espera = ESPERAS[_intento]
                    if al_pensar:
                        al_pensar(f"[el servicio está saturado (HTTP {r.status_code}): reintento en {espera} s] ")
                    for _ in range(espera * 10):
                        if cancelado and cancelado():
                            res.cancelada = True
                            return res
                        time.sleep(0.1)
                    return self.chat(mensajes, herramientas, temperatura=temperatura, top_p=top_p, top_k=top_k,
                                     max_tokens=max_tokens, pensar=pensar, presence_penalty=presence_penalty,
                                     presupuesto_pensar=presupuesto_pensar, al_pensar=al_pensar, al_texto=al_texto,
                                     al_herramienta=al_herramienta, cancelado=cancelado,
                                     sin_usar_herramientas=sin_usar_herramientas, _intento=_intento + 1)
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
                        if not primero and (d.get("content") or d.get("reasoning_content") or d.get("reasoning")
                                            or d.get("tool_calls")):
                            primero = time.time()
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
        fin = time.time()
        res.segundos = fin - inicio
        res.espera = (primero - inicio) if primero else 0.0
        # sin «timings» (APIs en la nube): se mide aquí. Escribir = desde la primera palabra; leer = tokens del prompt
        # entre lo que tardó en llegar la primera (en la nube incluye la cola: es aproximado)
        if not res.velocidad and res.tokens_salida:
            escribiendo = fin - primero if primero else 0.0
            # respuesta cortísima que llega de golpe: medir desde la primera palabra daría un número absurdo,
            # así que se usa el tiempo total (se queda corto, pero no sale en blanco)
            res.velocidad = res.tokens_salida / (escribiendo if escribiendo > 0.3 else max(res.segundos, 0.05))
        if not res.velocidad_lectura and res.tokens_prompt and res.espera > 0.05:
            res.velocidad_lectura = res.tokens_prompt / res.espera
        return res
