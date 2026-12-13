"""Pensar «auto»: decide si merece la pena que el modelo piense antes de responder a un mensaje.

Pensar es lo que hace bueno al duende en tareas de varios pasos, pero en un «hola» o un «gracias» solo hace esperar
(algún modelo grande llegó a pensar casi un minuto para un saludo). La regla es conservadora: solo se salta el pensamiento
cuando el mensaje entero es charla (saludos, gracias, «vale», despedidas...). Cualquier petición de verdad piensa.
"""
from __future__ import annotations

import re
import unicodedata

# palabras de charla: si el mensaje solo tiene estas, no hace falta pensar
SOCIAL = set("""
hola holi holaa holaaa buenas buenos buenas dias tardes noches hey ey eh oye ola
que tal como estas estais va vas andas todo bien bn
gracias grasias thx thanks ty muchas mil millon
vale vlae ok okey okay oki okis okk perfecto perfect genial guay guai chulo estupendo fenomenal brutal top
de acuerdo entendido entiendo claro claroo vale si sii sip sep no nop nope bueno weno buah
jaja jajaja jajajaja jeje jejeje jiji xd xdd lol haha hahaha
adios hasta luego pronto manana chao chau bye nos vemos
bien muy mucho genial buen trabajo crack maquina fiera mostro idolo eres un una lo has hecho
duende duendecillo tio tia colega bro amigo amiga pues y tu te a todo nada asi
nice cool great good morning hi hello
""".split())

# si aparece alguna de estas, es una petición aunque el resto sea charla («hola, ¿puedes...?»)
TAREA = re.compile(r"\b(haz|hazme|hacer|busca|buscar|mira|mirar|abre|abrir|crea|crear|pon|poner|dime|explica|"
                   r"puedes|podrias|quiero|necesito|ayuda|ayudame|arregla|cambia|borra|instala|descarga|lee|escribe|"
                   r"cuanto|cuanta|cuantos|cuantas|donde|cuando|cual|cuales|por que|porque|como se|que es|quien)\b")


def _normalizar(texto: str) -> str:
    t = unicodedata.normalize("NFKD", texto.lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = re.sub(r"[^a-z0-9ñ\s]", " ", t)   # fuera signos, emojis y puntuación
    return re.sub(r"\s+", " ", t).strip()


def necesita_pensar(texto: str, con_imagen: bool = False) -> bool:
    """True salvo que el mensaje sea solo charla corta (saludo, gracias, «vale», despedida...)."""
    if con_imagen:
        return True
    t = _normalizar(texto or "")
    if not t:
        return True
    palabras = t.split()
    if len(palabras) > 12:
        return True
    if TAREA.search(t):
        return True
    return not all(p in SOCIAL or re.fullmatch(r"(ja|je|ji|ha)+h?", p) for p in palabras)


def modo(pensar: bool, auto: bool) -> str:
    """Nombre del modo para la interfaz: auto | siempre | nunca."""
    if not pensar:
        return "nunca"
    return "auto" if auto else "siempre"
