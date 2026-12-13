"""Servidor LLM de mentira compatible con la API de llama-server (OpenAI), para probar Duende sin cargar el modelo.

Responde con guiones según palabras de la última petición del usuario y llama a herramientas de verdad, así que
toda la cadena (agente -> herramientas -> núcleo -> app) se prueba entera sin tocar la gráfica.

    python scripts/llm_falso.py [puerto]      (por defecto 8195)

Palabras clave: "crea" (escribe, edita y ejecuta), "carpeta" (list_dir + grep), "borra" (pide permiso),
"pregunta" (ask_user), "recuerda" (schedule), "lento" (respuesta lenta), "error" (herramienta que falla),
"tabla" (markdown rico). Sin palabra clave: piensa un poco y contesta con markdown.
"""
from __future__ import annotations

import asyncio
import json
import re
import sys
import time
import uuid

from aiohttp import web


NOTA = "[El usuario te escribe mientras trabajas"


def nota_reciente(mensajes: list[dict]) -> str:
    """Texto de la nota que el usuario mandó mientras trabajaba (si es lo último que ha dicho)."""
    for m in reversed(mensajes):
        c = m.get("content")
        if m["role"] == "user" and isinstance(c, str):
            if c.startswith(NOTA):
                return c.split("\n", 1)[1].lstrip("- ").strip() if "\n" in c else c
            if not c.startswith("[Imágenes devueltas"):
                return ""
    return ""


def ultimo_usuario(mensajes: list[dict]) -> tuple[str, int]:
    """Texto de la última petición real del usuario y cuántos resultados de herramienta hay después."""
    for i in range(len(mensajes) - 1, -1, -1):
        m = mensajes[i]
        c = m.get("content")
        if m["role"] == "user":
            texto = c if isinstance(c, str) else " ".join(p.get("text", "") for p in c if p.get("type") == "text")
            if texto.startswith("[Imágenes devueltas") or texto.startswith("[La carpeta") or texto.startswith(NOTA):
                continue
            pasos = sum(1 for x in mensajes[i + 1:] if x["role"] == "assistant")
            return texto, pasos
    return "", 0


def imagenes_del_usuario(mensajes: list[dict]) -> list[str]:
    """Tamaños («800×600») de las imágenes del último mensaje del usuario, si es suyo y no un resultado."""
    if not mensajes or mensajes[-1]["role"] != "user" or isinstance(mensajes[-1].get("content"), str):
        return []
    if any(p.get("type") == "text" and p.get("text", "").startswith("[Imágenes devueltas")
           for p in mensajes[-1].get("content") or []):
        return []   # capturas que devolvió una herramienta, no las pegó el usuario
    import base64
    import io
    tamaños = []
    for p in mensajes[-1].get("content") or []:
        if p.get("type") == "image_url":
            try:
                from PIL import Image
                url = p["image_url"]["url"]
                im = Image.open(io.BytesIO(base64.b64decode(url.split(",", 1)[1])))
                tamaños.append(f"{im.width}×{im.height}")
            except Exception:
                tamaños.append("?")
    return tamaños


def carpeta(mensajes: list[dict]) -> str:
    m = re.search(r"Carpeta de trabajo: (.+)", mensajes[0].get("content", ""))
    return m.group(1).strip() if m else "."


def llamada(nombre: str, args: dict) -> dict:
    return {"name": nombre, "arguments": json.dumps(args, ensure_ascii=False)}


def guion(mensajes: list[dict]) -> dict:
    """Devuelve {"pensar": str, "texto": str, "herramientas": [..]} para este paso."""
    sistema = mensajes[0].get("content", "") if mensajes else ""
    if sistema.startswith("Pones títulos"):
        pet = mensajes[-1]["content"].lower()
        for clave, titulo in (("crea", "Script de saludo en Python"), ("carpeta", "Revisar la carpeta"),
                              ("borra", "Limpiar temporales"), ("recuerda", "Recordatorio de la compra"),
                              ("tabla", "Comparativa de portátiles"), ("pregunta", "Elegir formato")):
            if clave in pet:
                return {"texto": titulo}
        return {"texto": "Charla rápida"}
    if sistema.startswith("Eres Duende, el ayudante del usuario en su PC. Te llega"):
        return {"texto": "Vale, me pongo."}
    if sistema.startswith("Resumes conversaciones"):
        return {"texto": "- El usuario pidió varias pruebas.\n- Todo funcionó."}
    texto, paso = ultimo_usuario(mensajes)
    t = texto.lower()
    cwd = carpeta(mensajes)
    sep = "\\" if "\\" in cwd else "/"
    nota = nota_reciente(mensajes)
    if nota:   # le han escrito a mitad de trabajo: lo reconoce y cambia de plan
        return {"pensar": "El usuario me ha corregido mientras trabajaba. Le hago caso.",
                "texto": f"Recibido a mitad de camino: «{nota}». Cambio de plan y lo dejo así."}
    if texto.startswith("[Aviso automático de Duende sobre procesos"):   # le avisa el vigilante: cuenta cómo fue
        m = re.search(r"proceso (p\d+) \(`[^`]*`\) ha terminado (bien|con código (-?\d+))", texto)
        if m:
            return {"texto": f"Ya ha terminado **{m.group(1)}**: todo bien." if m.group(2) == "bien" else
                    f"**{m.group(1)}** ha fallado (código {m.group(3)}). Miro qué ha pasado si quieres."}
        m = re.search(r"proceso (p\d+) \(`[^`]*`\) ha aparecido «([^»]*)»", texto)
        return {"texto": f"Ya está listo **{m.group(1)}**: ha salido «{m.group(2)}»." if m else "Recibido el aviso."}
    if "en segundo plano" in t:   # lanza algo de fondo y termina: el aviso llega luego solo
        servidor = "servidor" in t
        if servidor:
            orden = ("Write-Output 'arrancando'; Start-Sleep -Seconds 3; Write-Output 'Listening on http://localhost:3000'; "
                     "Start-Sleep -Seconds 20")
        elif "falla" in t:   # para ver el aviso de error (en rojo)
            orden = "Write-Output 'compilando...'; Start-Sleep -Seconds 4; Write-Output 'error: falta un punto y coma en main.c:12'; exit 1"
        else:
            orden = "Write-Output 'compilando...'; Start-Sleep -Seconds 4; Write-Output 'compilacion terminada: 0 errores'"
        args = {"command": orden, "background": True, **({"watch": "Listening on"} if servidor else {})}
        pasos = [
            {"pensar": "Es largo: lo lanzo en segundo plano y me avisarán al terminar.",
             "herramientas": [llamada("run_command", args)]},
            {"texto": "Arrancado en segundo plano (**p1**). Te aviso en cuanto esté listo." if servidor else
             "Lo he lanzado en segundo plano (**p1**). Te aviso cuando termine."},
        ]
        return pasos[min(paso, len(pasos) - 1)]
    fotos = imagenes_del_usuario(mensajes)
    if fotos:   # le han pegado imágenes: dice cuántas y de qué tamaño (prueba que le llegan de verdad)
        return {"texto": f"Me han llegado **{len(fotos)} imagen(es)**: " + ", ".join(fotos) + "."}
    m = re.search(r"[A-Za-z]:\\[^\n\"]+", texto)
    if m and "skill" in t and ("guárda" in t or "instala" in t):
        pasos = [
            {"pensar": "Me pasa una habilidad hecha: la instalo tal cual, sin reescribirla.",
             "herramientas": [llamada("skill", {"action": "import", "path": m.group(0).strip()})]},
            {"texto": "Instalada. La próxima vez que me pidas algo de eso, la sigo."},
        ]
        return pasos[min(paso, len(pasos) - 1)]
    if t.startswith("apréndete cómo se hace"):
        pasos = [
            {"pensar": "Me pide que guarde cómo se hizo como habilidad.",
             "herramientas": [llamada("skill", {"action": "save", "name": "script-saludo",
                                                "description": "Crear un script de saludo en Python y probarlo",
                                                "instructions": "1. Escribe saludo.py con una función saludar(nombre).\n"
                                                                "2. Pruébalo con `python saludo.py Nombre`.\n"
                                                                "3. Ojo: en PowerShell 5.1 no uses &&."})]},
            {"texto": "Guardada la habilidad **script-saludo**: la próxima vez lo hago directo."},
        ]
        return pasos[min(paso, len(pasos) - 1)]
    if "habilidad" in t:
        pasos = [
            {"herramientas": [llamada("skill", {"action": "use", "name": "script-saludo"})]},
            {"texto": "He seguido tu habilidad **script-saludo** paso a paso."},
        ]
        return pasos[min(paso, len(pasos) - 1)]
    if "otro día" in t or "ayer" in t:
        pasos = [
            {"pensar": "Habla de algo de otra conversación: lo busco.",
             "herramientas": [llamada("recall", {"query": "saludo script"})]},
            {"texto": "Sí: el otro día hicimos **saludo.py**, un script de saludo en Python, y lo probamos."},
        ]
        return pasos[min(paso, len(pasos) - 1)]
    if "web" in t:
        ruta = cwd.rstrip("\\/") + sep + "tarjeta.html"
        html = ("<!doctype html><html lang=\"es\"><head><meta charset=\"utf-8\"><title>Tarjeta</title>"
                "<link rel=\"stylesheet\" href=\"tarjeta.css\"></head><body><main class=\"tarjeta\"><h1>Hola, Lucía</h1>"
                "<p>Esta página la ha hecho tu duende.</p><button onclick=\"this.textContent='¡Pulsado!'\">Púlsame</button>"
                "</main></body></html>")
        css = ("body{margin:0;min-height:100vh;display:grid;place-items:center;background:#1b1714;font-family:system-ui;color:#f3e9da}"
               ".tarjeta{padding:32px 40px;border-radius:20px;background:#2a231d;box-shadow:0 20px 60px #0008}"
               "h1{margin:0 0 8px;color:#f5a742}button{margin-top:14px;padding:8px 16px;border-radius:10px;border:0;"
               "background:#f5a742;color:#1b1714;font-weight:600}")
        pasos = [
            {"pensar": "Hago una página sencilla con su hoja de estilos.",
             "herramientas": [llamada("write_file", {"path": ruta, "content": html}),
                              llamada("write_file", {"path": ruta[:-5] + ".css", "content": css})]},
            {"texto": "Hecha: **tarjeta.html** con su `tarjeta.css`. Ábrela en la vista previa."},
        ]
        return pasos[min(paso, len(pasos) - 1)]
    if "largo" in t:
        pasos = [{"pensar": f"Paso {i + 1} de un trabajo largo.",
                  "herramientas": [llamada("run_command", {"command": f"Start-Sleep -Milliseconds 900; echo paso{i + 1}"})]}
                 for i in range(4)] + [{"texto": "Terminado el trabajo largo, sin cambios de plan."}]
        return pasos[min(paso, len(pasos) - 1)]
    if "crea" in t:
        ruta = cwd.rstrip("\\/") + ("\\" if "\\" in cwd else "/") + "saludo.py"
        pasos = [
            {"pensar": "Me pide un script. Primero apunto la lista de tareas y luego escribo el archivo.",
             "texto": "Vale, te lo preparo.",
             "herramientas": [llamada("todo", {"items": [{"text": "Escribir saludo.py", "status": "in_progress"},
                                                         {"text": "Mejorar el mensaje", "status": "pending"},
                                                         {"text": "Probarlo", "status": "pending"}]}),
                              llamada("write_file", {"path": ruta, "content": "import sys\n\n\ndef saludar(nombre):\n    print(f\"Hola, {nombre}\")\n\n\nif __name__ == \"__main__\":\n    saludar(sys.argv[1] if len(sys.argv) > 1 else \"mundo\")\n"})]},
            {"pensar": "Ahora lo hago un poco más simpático.",
             "herramientas": [llamada("read_file", {"path": ruta}),
                              llamada("edit_file", {"path": ruta, "old_string": "print(f\"Hola, {nombre}\")",
                                                    "new_string": "print(f\"¡Hola, {nombre}! Soy tu duende ✦\")"})]},
            {"pensar": "Lo pruebo.",
             "herramientas": [llamada("todo", {"items": [{"text": "Escribir saludo.py", "status": "done"},
                                                         {"text": "Mejorar el mensaje", "status": "done"},
                                                         {"text": "Probarlo", "status": "in_progress"}]}),
                              llamada("run_command", {"command": f"python \"{ruta}\" Lucía"})]},
            {"texto": "Hecho. He creado **`saludo.py`** en tu carpeta de trabajo y lo he probado:\n\n"
                      "```\n¡Hola, Lucía! Soy tu duende ✦\n```\n\nPara usarlo: `python saludo.py TuNombre`."},
        ]
        return pasos[min(paso, len(pasos) - 1)]
    if "carpeta" in t:
        pasos = [
            {"pensar": "Miro qué hay en la carpeta y busco los TODO.",
             "herramientas": [llamada("list_dir", {"path": cwd}), llamada("grep", {"pattern": "TODO", "path": cwd})]},
            {"texto": "En tu carpeta hay unos pocos archivos y **ningún TODO pendiente**. Todo en orden."},
        ]
        return pasos[min(paso, len(pasos) - 1)]
    if "borra" in t:
        pasos = [
            {"pensar": "Borrar es peligroso: el agente pedirá permiso.",
             "herramientas": [llamada("run_command", {"command": "Remove-Item -Recurse -Force .\\temporal_de_prueba"})]},
            {"texto": "Listo, he intentado limpiar la carpeta temporal."},
        ]
        return pasos[min(paso, len(pasos) - 1)]
    if "pregunta" in t:
        pasos = [
            {"herramientas": [llamada("ask_user", {"question": "¿En qué formato lo quieres?", "options": ["PDF", "Word", "Markdown"]})]},
            {"texto": "Perfecto, lo dejo en ese formato."},
        ]
        return pasos[min(paso, len(pasos) - 1)]
    if "recuerda" in t:
        pasos = [
            {"herramientas": [llamada("schedule", {"action": "add", "kind": "reminder", "title": "Comprar pan",
                                                   "at": time.strftime("%Y-%m-%dT%H:%M", time.localtime(time.time() + 86400))})]},
            {"texto": "Apuntado: mañana a esta hora te aviso de **comprar pan**."},
        ]
        return pasos[min(paso, len(pasos) - 1)]
    if "error" in t:
        pasos = [
            {"herramientas": [llamada("read_file", {"path": cwd + "/no_existe_esto.txt"})]},
            {"texto": "Ese archivo no existe, así que no puedo leerlo. ¿Seguro que está en esta carpeta?"},
        ]
        return pasos[min(paso, len(pasos) - 1)]
    if "tabla" in t:
        return {"pensar": "Comparo tres opciones con datos inventados de prueba, en una tabla.",
                "texto": "Aquí tienes la comparativa:\n\n| Modelo | Peso | Batería | Precio |\n|---|---|---|---|\n"
                         "| Ligero 14 | 1,2 kg | 14 h | 899 € |\n| Pro 16 | 2,1 kg | 9 h | 1.499 € |\n| Medio 15 | 1,6 kg | 11 h | 1.099 € |\n\n"
                         "Mi elección: **Medio 15**. Equilibra peso y batería sin disparar el precio.\n\n"
                         "1. Si viajas mucho, el *Ligero 14*.\n2. Si editas vídeo, el *Pro 16*.\n\n"
                         "> Ojo: son datos de ejemplo.\n\n```python\nmejor = min(portatiles, key=lambda p: p.precio / p.bateria)\n```"}
    if "foto" in t:   # una imagen: la terminal debe enseñar el enlace (y la miniatura en Windows Terminal)
        pasos = [{"herramientas": [llamada("read_file", {"path": cwd.rstrip("\\/") + ("\\" if "\\" in cwd else "/") + "foto.png"})]},
                 {"texto": "Es un degradado de prueba, naranja arriba y azul abajo."}]
        return pasos[min(paso, len(pasos) - 1)]
    if "formula" in t or "fórmula" in t:   # formato en directo: fórmulas LaTeX, tabla y negritas, escrito despacio
        return {"pensar": "Me piden la fórmula de la ecuación de segundo grado.\nLa escribo en LaTeX, con un ejemplo "
                          "y una tabla de casos según el discriminante.\nTambién pongo la de Euler por si acaso.",
                "texto": "La **fórmula general** de $ax^2 + bx + c = 0$ es:\n\n$$x = \\frac{-b \\pm \\sqrt{b^2 - 4ac}}{2a}$$\n\n"
                         "Según el discriminante $\\Delta = b^2 - 4ac$:\n\n| Caso | Soluciones |\n|---|---|\n"
                         "| $\\Delta > 0$ | dos reales |\n| $\\Delta = 0$ | una doble |\n| $\\Delta < 0$ | dos complejas |\n\n"
                         "Y de regalo, la identidad de Euler: $e^{i\\pi} + 1 = 0$. Cuesta $5 y $10 no son fórmulas.",
                "lento": True}
    lento = "lento" in t
    return {"pensar": "El usuario me saluda o pregunta algo sencillo. Respondo corto y cercano." * (4 if lento else 1),
            "texto": "¡Hola! Soy **Duende**, tu agente local. Puedo trabajar con tus archivos, la terminal, internet "
                     "y el escritorio.\n\nPídeme algo concreto, por ejemplo:\n\n- «ordena mi carpeta de Descargas»\n"
                     "- «arregla los tests de mi proyecto»\n- «recuérdame mañana a las 9 llamar al taller»",
            "lento": lento}


def trozos(texto: str, n: int = 6):
    for i in range(0, len(texto), n):
        yield texto[i:i + n]


async def chat(request: web.Request):
    cuerpo = await request.json()
    mensajes = cuerpo.get("messages", [])
    g = guion(mensajes)
    pausa = 0.05 if g.get("lento") else 0.008
    texto_usuario, _ = ultimo_usuario(mensajes)
    if "espera" in texto_usuario.lower() and not mensajes[0].get("content", "").startswith(("Pones", "Eres Duende, el ayudante")):
        await asyncio.sleep(20)   # como si leyera un prompt enorme: no manda nada hasta pasados 20 s
    resp = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
    await resp.prepare(request)
    cid = "chatcmpl-" + uuid.uuid4().hex[:8]

    async def enviar(delta: dict, fin: str | None = None, extra: dict | None = None):
        d = {"id": cid, "object": "chat.completion.chunk", "choices": [{"index": 0, "delta": delta, "finish_reason": fin}]}
        if extra:
            d.update(extra)
        await resp.write(f"data: {json.dumps(d, ensure_ascii=False)}\n\n".encode())

    inicio = time.time()
    salida = 0
    pensar = cuerpo.get("chat_template_kwargs", {}).get("enable_thinking", True)
    if g.get("pensar") and pensar:
        for t in trozos(g["pensar"]):
            await enviar({"reasoning_content": t}); salida += 2
            await asyncio.sleep(pausa)
    if g.get("texto"):
        for t in trozos(g["texto"]):
            await enviar({"content": t}); salida += 2
            await asyncio.sleep(pausa)
    for i, h in enumerate(g.get("herramientas") or []):
        await enviar({"tool_calls": [{"index": i, "id": f"call_{uuid.uuid4().hex[:8]}", "type": "function",
                                      "function": {"name": h["name"], "arguments": ""}}]})
        for t in trozos(h["arguments"], 24):
            await enviar({"tool_calls": [{"index": i, "function": {"arguments": t}}]})
            await asyncio.sleep(pausa / 2)
        salida += len(h["arguments"]) // 3
    fin = "tool_calls" if g.get("herramientas") else "stop"
    segundos = max(0.01, time.time() - inicio)
    prompt = len(json.dumps(mensajes)) // 4
    await enviar({}, fin, {"usage": {"prompt_tokens": prompt, "completion_tokens": salida},
                           "timings": {"predicted_per_second": round(salida / segundos, 1), "prompt_per_second": 180.0}})
    await resp.write(b"data: [DONE]\n\n")
    return resp


async def salud(_):
    return web.json_response({"status": "ok"})


async def tokenize(request):
    d = await request.json()
    return web.json_response({"tokens": list(range(len(d.get("content", "")) // 4))})


def main():
    puerto = int(sys.argv[1]) if len(sys.argv) > 1 else 8195
    app = web.Application(client_max_size=50 * 1024 * 1024)
    app.router.add_post("/v1/chat/completions", chat)
    app.router.add_get("/health", salud)
    app.router.add_post("/tokenize", tokenize)
    print(f"LLM falso en http://127.0.0.1:{puerto}/v1", flush=True)
    web.run_app(app, host="127.0.0.1", port=puerto, print=None)


if __name__ == "__main__":
    main()
