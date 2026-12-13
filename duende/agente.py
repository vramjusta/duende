"""Bucle del agente: modelo -> herramientas -> modelo, con anti-bucles y compactación de contexto."""
from __future__ import annotations

import difflib
import json
import re
import time
from dataclasses import dataclass, field
from typing import Optional

from . import config, fondo
from . import prompt as prompt_mod
from .llm import Cliente, ErrorModelo, Respuesta
from .pensar import necesita_pensar
from .tools import POR_NOMBRE, Contexto, Resultado, esquemas
from .tools.base import recortar


class Oyente:
    """La UI implementa estos métodos; el modo sin pantalla los deja vacíos."""
    def inicio_paso(self, n: int): ...
    def pensamiento(self, trozo: str): ...
    def texto(self, trozo: str): ...
    def preparando_herramienta(self, nombre: str): ...
    def fin_respuesta(self, r: Respuesta): ...
    def herramienta_inicio(self, nombre: str, args: dict, resumen: str): ...
    def herramienta_fin(self, nombre: str, args: dict, res: Resultado, segundos: float): ...
    def aviso(self, texto: str): ...
    def compactando(self): ...
    def notas_leidas(self, ids: list[str]): ...
    def aviso_fondo(self, avisos: list[dict]): ...   # un proceso de fondo ha terminado (o ha dicho lo vigilado)


@dataclass
class EstadoTurno:
    pasos: int = 0
    repeticiones: dict = field(default_factory=dict)
    ultima_firma: str = ""
    errores_seguidos: int = 0
    errores_total: int = 0
    recientes: list = field(default_factory=list)      # firmas normalizadas de las últimas llamadas
    resultados: dict = field(default_factory=dict)     # huella de resultado -> veces visto
    sin_avance: int = 0                                # pasos seguidos sin nada nuevo (error, repetido o casi igual)
    avisos_atasco: int = 0
    en_blanco: int = 0
    aviso_aprender: bool = False
    herr_fallo: str = ""                               # herramienta del último error
    uso_habilidad: bool = False


# herramientas cuyo resultado cambia aunque la llamada sea igual (mirar la pantalla, esperar un proceso...)
SIN_CONTROL_REPETICION = ("screenshot", "process", "todo", "ask_user")
# herramientas que CAMBIAN algo: si salen bien es avance aunque se parezcan a la anterior (editar a trozos, pulsar)
CAMBIAN = ("edit_file", "write_file", "computer", "memory", "skill", "schedule", "windows", "clipboard")


def firma_normal(nombre: str, args: dict) -> str:
    """Firma de una llamada para comparar «casi iguales»: minúsculas, números a 0 y espacios colapsados."""
    t = nombre + " " + json.dumps(args, sort_keys=True, ensure_ascii=False).lower()
    t = re.sub(r"\d+", "0", t)
    return re.sub(r"\s+", " ", t)


def casi_igual(firma: str, previas: list[str], umbral: float = 0.85) -> bool:
    nombre = firma.split(" ", 1)[0]
    for q in previas:
        if q.split(" ", 1)[0] == nombre and difflib.SequenceMatcher(None, firma, q).ratio() >= umbral:
            return True
    return False


def huella_resultado(texto: str) -> str:
    t = re.sub(r"\d+(\.\d+)?", "0", (texto or "")[:3000])
    return re.sub(r"\s+", " ", t).strip()


AVISO_ATASCO = (
    "\n\n[AVISO: llevas {n} pasos sin avanzar (errores, llamadas repetidas o casi iguales, o el mismo resultado). "
    "Tantear variantes no va a funcionar. ANTES de la siguiente herramienta:\n"
    "1. Escribe en una frase qué has aprendido y por qué no funciona lo que estabas probando.\n"
    "2. Si no sabes con seguridad cómo se hace, búscalo: web_search con el modelo/programa/versión exactos "
    "(«cómo X en <modelo>») y abre la mejor fuente.\n"
    "3. Elige un enfoque DISTINTO (otra herramienta, otra vía, administrador si es de permisos) y escribe el plan.\n"
    "Si no hay más vías, para y explica al usuario qué has probado y qué necesitas de él.]"
)
AVISO_ATASCO_FUERTE = (
    "\n\n[AVISO: {n} pasos seguidos sin avanzar. No sigas probando: contesta YA al usuario con lo que has descubierto, "
    "lo que has probado, por qué no ha funcionado y qué propones (o pregúntale lo que te falta).]"
)
AVISO_APRENDER = (
    "\n\n[Nota: esto te ha costado y ahora ha funcionado. Cuando termines la tarea, ANTES de contestar, guarda lo "
    "que funcionó con skill(action='save'): nombre corto y general (p. ej. 'ordenar-descargas'), description "
    "de una línea que diga cuándo usarla, e instructions con los pasos exactos que funcionaron y lo que NO "
    "funcionó para no repetirlo. Si fue algo de una sola vez sin valor para el futuro, no guardes nada.]"
)
RESUMEN_FINAL = (
    "[Sistema] {motivo} No uses más herramientas. Explica al usuario en pocas líneas: qué has conseguido, qué falta, "
    "qué ha fallado y por qué (lo que hayas visto, sin inventar), y qué propones. Si se puede seguir, dile que "
    "escriba «sigue»."
)
EMPUJON_EN_BLANCO = (
    "[Sistema] Tu última respuesta ha salido en blanco: el usuario no ha visto nada. Si has terminado, dile en pocas "
    "líneas qué has hecho y qué has visto (por ejemplo, lo que aparece en la captura). Si no has terminado, sigue "
    "con la siguiente herramienta."
)


def reparar_json(texto: str) -> dict:
    texto = (texto or "").strip()
    if not texto:
        return {}
    try:
        v = json.loads(texto)
        return v if isinstance(v, dict) else {"value": v}
    except json.JSONDecodeError:
        pass
    # quitar vallas de código o texto alrededor
    m = re.search(r"\{.*\}", texto, re.S)
    if m:
        try:
            return json.loads(m.group(0))
        except json.JSONDecodeError:
            pass
    raise ValueError(f"los argumentos no son JSON válido: {texto[:300]}")


class Agente:
    def __init__(self, cliente: Cliente, ajustes, ctx: Contexto, oyente: Oyente | None = None,
                 memoria: str = "", excluir: set[str] | None = None, sistema: str | None = None):
        self.cliente = cliente
        self.aj = ajustes
        self.ctx = ctx
        self.oyente = oyente or Oyente()
        self.excluir = excluir or set()
        self.herramientas = esquemas(self.excluir)
        self.mensajes: list[dict] = [{"role": "system", "content": sistema or prompt_mod.construir(ctx.cwd, ctx.plataforma, memoria)}]
        self.tokens_usados = 0
        self.ultima_velocidad = 0.0
        self.ultima_lectura = 0.0      # tokens/s leyendo el prompt (aprox. en la nube)
        self.registro: list[dict] = []   # eventos para guardar la sesión
        self.llamada_actual = ""          # id de la llamada a herramienta en curso (para emparejar en la UI)
        self.pensar_turno = bool(getattr(ajustes, "pensar", True))
        # notas que el usuario escribe MIENTRAS trabaja: se leen entre paso y paso ([{id, texto}], las da la terminal)
        self.leer_notas = None
        self.es_subagente = False
        ctx.datos["agente"] = self   # la herramienta agent lanza subagentes desde aquí

    def _poner_modelo(self):
        """Que sepa con qué modelo exacto funciona: lo pregunta al servidor en cada turno (puede haber cambiado
        a mitad de conversación) y, si no responde, usa el de los ajustes. Solo toca el prompt si ha cambiado."""
        preguntar = getattr(self.cliente, "modelo_cargado", None)
        gguf = (preguntar() if callable(preguntar) else "") or getattr(self.aj, "gguf", "")
        if not gguf or not self.mensajes or self.mensajes[0].get("role") != "system":
            return
        seccion = prompt_mod.seccion_modelo(gguf)
        actual = self.mensajes[0]["content"]
        if seccion in actual:
            return
        patron = re.compile(r"\n\n# Tu modelo\n.*?(?=\n\n# |\Z)", re.S)
        nuevo = patron.sub(lambda _: "\n\n" + seccion, actual) if patron.search(actual) else actual + "\n\n" + seccion
        self.mensajes[0] = {**self.mensajes[0], "content": nuevo}

    def _presupuesto(self, est: EstadoTurno) -> int:
        """Cuánto puede pensar en este paso. Con «pensar siempre», lo de siempre. En «auto»: más en el primer paso
        (decidir cómo hacerlo) y tras un fallo (cambiar de plan); poco en el resto, que suele ser mirar el resultado
        y seguir. Medido: en las baterías casi ningún paso necesita más (mediana ~30 tokens), pero de vez en cuando
        le daba vueltas a algo ya resuelto y eso es lo que se nota como «piensa demasiado»."""
        if not getattr(self.aj, "pensar_auto", False):
            return self.aj.presupuesto_pensar
        inicio = min(self.aj.presupuesto_pensar, getattr(self.aj, "presupuesto_pensar_inicio", 2048))
        if est.pasos <= 1 or est.errores_seguidos or est.sin_avance:
            return inicio
        return min(inicio, getattr(self.aj, "presupuesto_pensar_paso", 768))

    # ------------------------------------------------------------------ turno
    def turno(self, texto_usuario: str, imagenes: list[str] | None = None, pensar: bool | None = None) -> str:
        self.ctx.datos["cancelar"] = False
        if pensar is None:   # pensar «auto»: en un «hola» o un «gracias» no hace falta (solo hace esperar)
            pensar = self.aj.pensar and (not getattr(self.aj, "pensar_auto", False)
                                         or necesita_pensar(texto_usuario, bool(imagenes)))
        self.pensar_turno = pensar
        self._poner_modelo()
        if imagenes:
            contenido = [{"type": "text", "text": texto_usuario}] + [
                {"type": "image_url", "image_url": {"url": u}} for u in imagenes]
            self.mensajes.append({"role": "user", "content": contenido})
        else:
            self.mensajes.append({"role": "user", "content": texto_usuario})
        est = EstadoTurno()
        final = ""
        while True:
            if self.ctx.datos.get("cancelar"):
                self.oyente.aviso("Parado.")
                break
            if est.pasos >= self.aj.max_pasos:
                self.oyente.aviso(f"He llegado al límite de {self.aj.max_pasos} pasos en esta petición.")
                final = self._resumen_final(f"Has llegado al límite de {self.aj.max_pasos} pasos de esta petición.")
                break
            est.pasos += 1
            self._recoger_notas()
            self._recoger_avisos()
            self._compactar_si_hace_falta()
            self.oyente.inicio_paso(est.pasos)
            try:
                r = self.cliente.chat(
                    self.mensajes, self.herramientas,
                    **config.muestreo(self.aj),
                    max_tokens=self.aj.max_tokens, pensar=self.pensar_turno,
                    presupuesto_pensar=self._presupuesto(est),
                    al_pensar=self.oyente.pensamiento, al_texto=self.oyente.texto,
                    al_herramienta=self.oyente.preparando_herramienta,
                    cancelado=lambda: bool(self.ctx.datos.get("cancelar")),
                )
            except ErrorModelo as e:
                self.oyente.aviso(str(e))
                break
            self.oyente.fin_respuesta(r)
            if r.tokens_prompt:
                self.tokens_usados = r.tokens_prompt + r.tokens_salida
            self.ultima_velocidad = r.velocidad or self.ultima_velocidad
            self.ultima_lectura = r.velocidad_lectura or self.ultima_lectura
            msg = {"role": "assistant", "content": r.contenido.strip()}
            if r.razonamiento.strip():
                msg["reasoning_content"] = r.razonamiento.strip()
            if r.llamadas:
                msg["tool_calls"] = [{"id": c["id"], "type": "function",
                                      "function": {"name": c["name"], "arguments": c["arguments"] or "{}"}}
                                     for c in r.llamadas]
            self.mensajes.append(msg)
            if r.cancelada:
                self.oyente.aviso("Parado.")
                # dejamos respuestas vacías para que el historial siga siendo válido
                for c in r.llamadas:
                    self.mensajes.append({"role": "tool", "tool_call_id": c["id"], "content": "Cancelado por el usuario."})
                break
            if not r.llamadas:
                final = r.contenido.strip()
                if r.fin == "length" and not final:
                    self.oyente.aviso("La respuesta se cortó por longitud.")
                if not final and est.en_blanco < 2 and est.pasos > 1:
                    # Qwen a veces se queda en blanco tras mirar una captura: que lo diga o siga, en vez de callar
                    est.en_blanco += 1
                    self.mensajes.append({"role": "user", "content": EMPUJON_EN_BLANCO})
                    continue
                if self._hay_notas():   # le escribieron mientras contestaba: sigue con eso en el mismo turno
                    continue
                break
            if not self._ejecutar_llamadas(r.llamadas, est):
                if not self.ctx.datos.get("cancelar"):   # parado por no avanzar: que explique qué pasa
                    final = self._resumen_final("Llevas muchos pasos sin avanzar (fallos o lo mismo una y otra vez), "
                                                "así que te paro aquí.")
                break
        return final

    def _resumen_final(self, motivo: str) -> str:
        """Una última respuesta sin herramientas: qué ha hecho, qué falla y qué propone (en vez de cortar callado)."""
        self.mensajes.append({"role": "user", "content": RESUMEN_FINAL.format(motivo=motivo)})
        self.oyente.inicio_paso(0)
        try:
            r = self.cliente.chat(
                self.mensajes, self.herramientas, **config.muestreo(self.aj),
                max_tokens=self.aj.max_tokens, pensar=False,
                al_texto=self.oyente.texto, sin_usar_herramientas=True,
                cancelado=lambda: bool(self.ctx.datos.get("cancelar")),
            )
        except ErrorModelo as e:
            self.oyente.aviso(str(e))
            return ""
        texto = r.contenido.strip()
        if r.llamadas or "<tool_call>" in texto or "<function=" in texto:
            texto = ""   # aun así intentó usar una herramienta: mejor nada que XML suelto
        self.oyente.fin_respuesta(r)
        if texto:
            self.mensajes.append({"role": "assistant", "content": texto})
        return texto

    # ----------------------------------------------------------------- notas
    def _hay_notas(self) -> bool:
        """¿Le han escrito, o ha acabado algo de fondo, mientras contestaba? Entonces sigue en el mismo turno."""
        try:
            if self.leer_notas and self.leer_notas(solo_mirar=True):
                return True
        except Exception:
            pass
        return fondo.hay_avisos(self.ctx)

    def _recoger_avisos(self) -> bool:
        """Mete en la conversación los avisos de procesos en segundo plano que han terminado (o dicho lo vigilado)."""
        avisos = fondo.vigilante(self.ctx).sacar() if fondo.hay_avisos(self.ctx) else []
        if not avisos:
            return False
        self.mensajes.append({"role": "user", "content": fondo.texto_para_modelo(avisos)})
        try:
            self.oyente.aviso_fondo(avisos)
        except Exception:
            pass
        return True

    def _recoger_notas(self) -> bool:
        """Mete en la conversación lo que el usuario ha escrito mientras trabajabas (corrige el rumbo a mitad)."""
        if not self.leer_notas:
            return False
        try:
            notas = self.leer_notas()
        except Exception:
            return False
        if not notas:
            return False
        texto = "\n".join(f"- {n['texto']}" for n in notas)
        self.mensajes.append({"role": "user", "content": "[El usuario te escribe mientras trabajas. Tenlo en cuenta "
                              "desde ya; si cambia lo que quería, haz caso a esto]\n" + texto})
        self.oyente.notas_leidas([n["id"] for n in notas])
        return True

    # ------------------------------------------------------------ herramientas
    def _ejecutar_llamadas(self, llamadas: list[dict], est: EstadoTurno) -> bool:
        imagenes_pendientes: list[str] = []
        seguir = True
        for c in llamadas:
            nombre = c["name"].strip()
            self.llamada_actual = c.get("id", "")
            inicio = time.time()
            herramienta = POR_NOMBRE.get(nombre)
            args: dict = {}
            if herramienta is None or nombre in self.excluir:
                disponibles = ", ".join(h["function"]["name"] for h in self.herramientas)
                res = Resultado(f"Error: no existe la herramienta '{nombre}'. Disponibles: {disponibles}", error=True)
            else:
                try:
                    args = reparar_json(c["arguments"])
                    faltan = [k for k in herramienta.parametros.get("required", []) if k not in args]
                    if faltan:
                        raise ValueError(f"faltan parámetros obligatorios: {', '.join(faltan)}")
                except ValueError as e:
                    res = Resultado(f"Error: {e}", error=True)
                else:
                    res = self._con_permiso(herramienta, args)
            if nombre == "skill":
                est.uso_habilidad = True
            firma = nombre + json.dumps(args, sort_keys=True, ensure_ascii=False)
            veces = est.repeticiones.get(firma, 0) + 1
            est.repeticiones[firma] = veces
            controlar = nombre not in SIN_CONTROL_REPETICION
            limite_exacta = 4 if nombre == "computer" else 3   # pulsar «Siguiente» varias veces es normal
            if veces >= limite_exacta and controlar:
                res.texto += ("\n\n[AVISO: es la vez número %d que haces exactamente esta llamada. "
                              "No va a dar otro resultado: cambia de enfoque o termina y explica qué pasa.]" % veces)
                if veces >= limite_exacta + 2:
                    seguir = False
            # ¿ha avanzado? Un paso no avanza si falla, si repite (o casi) una llamada reciente, o si devuelve
            # lo mismo que ya había visto. Así se pillan los bucles de «Get-Process *algo*» con variaciones.
            normal = firma_normal(nombre, args)
            repetida = veces > 1 or (nombre not in CAMBIAN and casi_igual(normal, est.recientes[-8:]))
            huella = huella_resultado(res.texto)
            visto = est.resultados.get(huella, 0)
            est.resultados[huella] = visto + 1
            est.recientes.append(normal)
            if controlar:
                nuevo = not res.error and veces == 1 and not (visto and nombre not in CAMBIAN)
                if (nuevo and est.errores_seguidos >= 2 and est.errores_total >= 2 and nombre == est.herr_fallo
                        and not est.aviso_aprender
                        and not est.uso_habilidad):
                    # venía de fallar varias veces y por fin sale: que se guarde la receta al terminar
                    est.aviso_aprender = True
                    res.texto += AVISO_APRENDER
                if not nuevo:
                    est.sin_avance += 1
                elif not repetida:
                    est.sin_avance = 0
                # (casi igual a una reciente pero con resultado nuevo: ni suma ni reinicia, así los bucles de
                # variantes «Get-Process *algo*», «Get-Process -Name *algo*»... no se esconden)
                if est.sin_avance in (3, 6):
                    est.avisos_atasco += 1
                    res.texto += (AVISO_ATASCO if est.sin_avance == 3 else AVISO_ATASCO_FUERTE).format(n=est.sin_avance)
                elif est.sin_avance >= 9:
                    seguir = False
            if res.error:
                est.errores_total += 1
                est.herr_fallo = nombre
            est.errores_seguidos = est.errores_seguidos + 1 if res.error else 0
            if est.errores_seguidos == 4 and est.sin_avance not in (3, 6):
                res.texto += "\n\n[AVISO: llevas 4 errores seguidos. Para, piensa qué falla y prueba otra forma.]"
            if nombre == "web_search":
                est.busquedas = getattr(est, "busquedas", 0) + 1
                if est.busquedas in (5, 8):
                    res.texto += (f"\n\n[AVISO: llevas {est.busquedas} búsquedas para esta petición. Si con lo encontrado "
                                  "no aparece, no sigas probando variantes: di claramente que no lo has encontrado y qué "
                                  "has visto en su lugar.]")
            est.llamadas = getattr(est, "llamadas", 0) + 1
            if est.llamadas in (20, 35):
                res.texto += (f"\n\n[AVISO: llevas {est.llamadas} herramientas en esta petición. Si ya tienes la respuesta, "
                              "contesta. Si no avanzas, para y explica al usuario qué has encontrado y qué falta.]")
            texto = recortar(res.texto, self.aj.max_salida_herramienta)
            self.mensajes.append({"role": "tool", "tool_call_id": c["id"], "content": texto})
            imagenes_pendientes += res.imagenes
            self.oyente.herramienta_fin(nombre, args, res, time.time() - inicio)
            self.registro.append({"t": time.time(), "herramienta": nombre, "args": args, "error": res.error})
            if self.ctx.datos.get("cancelar"):
                seguir = False
        if imagenes_pendientes:
            contenido = [{"type": "text", "text": "[Imágenes devueltas por la herramienta]"}] + [
                {"type": "image_url", "image_url": {"url": u}} for u in imagenes_pendientes[-3:]]
            self.mensajes.append({"role": "user", "content": contenido})
        if not seguir:
            self.oyente.aviso("Parado." if self.ctx.datos.get("cancelar") else
                              "Paro: el modelo llevaba muchos pasos sin avanzar (repitiendo lo mismo o fallando).")
        return seguir

    def _con_permiso(self, herramienta, args) -> Resultado:
        resumen = herramienta.resumen(args)
        motivo = herramienta.peligro(args, self.ctx) if self.ctx.modo != "libre" else None
        if motivo and self.ctx.confirmar:
            detalle = args.get("command") or json.dumps(args, ensure_ascii=False)[:400]
            if not self.ctx.confirmar(f"{herramienta.nombre}: {motivo}", detalle):
                return Resultado("El usuario NO ha permitido esta acción. No la repitas; sigue de otra forma o pregunta qué prefiere.", error=True)
        self.oyente.herramienta_inicio(herramienta.nombre, args, resumen)
        try:
            return herramienta.ejecutar(args, self.ctx)
        except KeyboardInterrupt:
            self.ctx.datos["cancelar"] = True
            return Resultado("Cancelado por el usuario.", error=True)
        except Exception as e:
            return Resultado(f"Error interno de la herramienta: {e.__class__.__name__}: {e}", error=True)

    # -------------------------------------------------------------- contexto
    def _compactar_si_hace_falta(self, forzar: bool = False) -> None:
        limite = int(self.aj.contexto * 0.78)
        if not forzar and self.tokens_usados < limite:
            return
        # cortar en el último mensaje de usuario "real" que deje algo que resumir
        indices = [i for i, m in enumerate(self.mensajes) if m["role"] == "user" and isinstance(m["content"], str)]
        if len(self.mensajes) < 6:
            return
        corte = indices[-1] if indices and indices[-1] > 2 else len(self.mensajes) - 1
        viejos = self.mensajes[1:corte]
        if not viejos:
            # un único turno enorme: recortar resultados antiguos de herramientas
            for m in self.mensajes[1:-6]:
                if m["role"] == "tool" and len(m["content"]) > 2000:
                    m["content"] = m["content"][:1500] + "\n[... resultado antiguo recortado para ahorrar contexto ...]"
            self.tokens_usados = int(self.tokens_usados * 0.7)
            return
        self.oyente.compactando()
        texto = []
        for m in viejos:
            c = m.get("content")
            if isinstance(c, list):
                c = " ".join(p.get("text", "") for p in c if p.get("type") == "text")
            if m["role"] == "assistant" and m.get("tool_calls"):
                c = (c or "") + " " + "; ".join(f"{t['function']['name']}({t['function']['arguments'][:200]})" for t in m["tool_calls"])
            texto.append(f"{m['role'].upper()}: {recortar(str(c or ''), 3000)}")
        peticion = [
            {"role": "system", "content": "Resumes conversaciones de trabajo entre un usuario y su agente."},
            {"role": "user", "content": "Resume esta conversación para poder seguir trabajando sin ella. Incluye: qué quiere "
             "el usuario, decisiones tomadas, archivos y rutas tocados, comandos importantes, resultados, errores y lo que "
             "queda pendiente. Sé concreto, en viñetas.\n\n" + recortar("\n\n".join(texto), 200000)},
        ]
        try:
            r = self.cliente.chat(peticion, None, max_tokens=3000, pensar=False, temperatura=0.3)
            resumen = r.contenido.strip()
        except ErrorModelo:
            resumen = recortar("\n".join(texto), 12000)
        self.mensajes = [self.mensajes[0],
                         {"role": "user", "content": f"[Resumen de la conversación anterior]\n{resumen}"},
                         {"role": "assistant", "content": "Entendido, sigo desde aquí."},
                         *self.mensajes[corte:]]
        self.tokens_usados = self.cliente.contar_tokens(json.dumps(self.mensajes, ensure_ascii=False)[:400000])

    def compactar(self):
        self._compactar_si_hace_falta(forzar=True)

    def reiniciar(self, memoria: str = ""):
        from .tools.shells import cerrar_todas
        cerrar_todas(self.ctx)   # conversación nueva: las shells de la anterior ya no las va a usar nadie
        self.mensajes = [{"role": "system", "content": prompt_mod.construir(self.ctx.cwd, self.ctx.plataforma, memoria)}]
        self.tokens_usados = 0
        self.ctx.datos.pop("leidos", None)
