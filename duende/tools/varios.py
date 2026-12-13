"""Lista de tareas, preguntar al usuario y memoria a largo plazo."""
from __future__ import annotations

import datetime as dt
from pathlib import Path

from .base import Contexto, Herramienta, Resultado
from .. import config


class ListaTareas(Herramienta):
    nombre = "todo"
    descripcion = (
        "Keep a short checklist for multi-step jobs (3+ steps). Send the whole list each time with each item's status: "
        "pending, in_progress or done. Keep exactly one item in_progress while working."
    )
    parametros = {
        "type": "object",
        "properties": {
            "items": {"type": "array", "items": {
                "type": "object",
                "properties": {"text": {"type": "string"},
                               "status": {"type": "string", "enum": ["pending", "in_progress", "done"]}},
                "required": ["text", "status"]}},
        },
        "required": ["items"],
    }

    def resumen(self, args):
        items = args.get("items") or []
        hechas = sum(1 for i in items if i.get("status") == "done")
        return f"{hechas}/{len(items)} hechas"

    def ejecutar(self, args, ctx: Contexto) -> Resultado:
        items = [i for i in (args.get("items") or []) if isinstance(i, dict) and i.get("text")]
        ctx.todo = items
        marcas = {"done": "[x]", "in_progress": "[>]", "pending": "[ ]"}
        lista = "\n".join(f"{marcas.get(i.get('status'), '[ ]')} {i['text']}" for i in items)
        return Resultado("Lista actualizada:\n" + lista, vista={"todo": items})


class Preguntar(Herramienta):
    nombre = "ask_user"
    descripcion = (
        "Ask the user a question and wait for the answer. Only when you really cannot continue: the request is ambiguous "
        "in a way that changes the result, or you need data only the user has (a password, a choice). "
        "Do not ask for permission for normal work and do not ask things you can find out yourself."
    )
    parametros = {
        "type": "object",
        "properties": {
            "question": {"type": "string"},
            "options": {"type": "array", "items": {"type": "string"}, "description": "Optional suggested answers."},
        },
        "required": ["question"],
    }

    def resumen(self, args):
        return args.get("question", "")[:80]

    def ejecutar(self, args, ctx: Contexto) -> Resultado:
        if not ctx.preguntar:
            return Resultado("No hay usuario disponible ahora: decide tú con la opción más razonable y explícalo al final.")
        resp = ctx.preguntar(args.get("question", ""), args.get("options") or [])
        return Resultado(f"Respuesta del usuario: {resp}")


class Memoria(Herramienta):
    nombre = "memory"
    descripcion = (
        "Long-term memory about the user that persists between sessions (it is shown to you at the start of every session). "
        "Use add when the user tells you a lasting preference, a fact about themselves, their projects or how they want "
        "things done. Use remove to delete an outdated line (give part of its text). Do not store secrets or one-off details."
    )
    parametros = {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["add", "remove", "read"]},
            "text": {"type": "string"},
        },
        "required": ["action"],
    }

    def ejecutar(self, args, ctx: Contexto) -> Resultado:
        ruta = ctx.datos.get("memoria_ruta") or config.MEMORIA
        ruta.parent.mkdir(parents=True, exist_ok=True)
        actual = ruta.read_text(encoding="utf-8") if ruta.exists() else ""
        a = args.get("action")
        texto = (args.get("text") or "").strip()
        if a == "read":
            return Resultado(actual or "(memoria vacía)")
        if not texto:
            return Resultado("Error: falta text.", error=True)
        if a == "add":
            linea = f"- {texto} ({dt.date.today().isoformat()})"
            ruta.write_text(actual.rstrip("\n") + "\n" + linea + "\n", encoding="utf-8")
            return Resultado(f"Guardado en memoria: {texto}")
        lineas = actual.splitlines()
        quedan = [l for l in lineas if texto.lower() not in l.lower() or not l.startswith("- ")]
        if len(quedan) == len(lineas):
            return Resultado(f"No encontré «{texto}» en la memoria.", error=True)
        ruta.write_text("\n".join(quedan) + "\n", encoding="utf-8")
        return Resultado(f"Borradas {len(lineas) - len(quedan)} línea(s).")


class Habilidad(Herramienta):
    nombre = "skill"
    descripcion = (
        "Your saved procedures (skills) for this user's recurring jobs; the list is in the system prompt under "
        "'Tus habilidades'. action='use' + name: read a skill's steps BEFORE doing a job it covers, then follow them. "
        "action='save' + name + description + instructions: save how to do a job so next time it goes right at once. "
        "Save when the user asks you to learn or remember how to do something ('apréndetelo', 'guarda cómo se "
        "hace', '/aprende'), or on your own right after a task that was hard (several failed tries) and finally "
        "worked, if it can happen again. Use general names ('ordenar-descargas', not 'lo-de-hoy'). description = one line saying when to use it. instructions = "
        "concrete numbered steps with the exact paths, commands, URLs, settings and gotchas you found (what failed and "
        "what worked), no chit-chat. Saving with an existing name updates it. action='list' lists them. "
        "action='import' + path: install a skill the user gives you (a SKILL.md file, a skill folder with its scripts, "
        "or a URL) exactly as it is, without rewriting it. Use it when the user says 'lee este skill y guárdalo', "
        "'instala esta habilidad', 'guárdate este SKILL.md'. Do not use save for that."
    )
    parametros = {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["use", "save", "list", "import"]},
            "name": {"type": "string", "description": "Short kebab-case name, e.g. 'exportar-facturas'."},
            "description": {"type": "string", "description": "For save: one line, when to use this skill."},
            "instructions": {"type": "string", "description": "For save: the steps in Markdown."},
            "path": {"type": "string", "description": "For import: the SKILL.md file, the skill folder or a URL."},
        },
        "required": ["action"],
    }

    def resumen(self, args):
        return args.get("name") or args.get("path") or args.get("action", "")

    def peligro(self, args, ctx):
        # una habilidad cambia cómo trabajará en el futuro: que el usuario la vea antes de guardarla
        # (salvo que la haya pedido él con /aprende, que la autoriza para ese turno)
        if args.get("action") == "save" and not ctx.datos.get("aprender_autorizado"):
            return f"guardar la habilidad «{args.get('name', '')}» (la usará en el futuro)"
        if args.get("action") == "import":   # puede venir de internet: que la vea quien la vaya a usar
            return f"instalar una habilidad desde {args.get('path', '')} (la seguirá en el futuro)"
        return None

    def ejecutar(self, args, ctx: Contexto) -> Resultado:
        from .. import habilidades
        a = args.get("action")
        if a == "list":
            lista = habilidades.listar()
            if not lista:
                return Resultado("Todavía no tienes habilidades guardadas.")
            return Resultado("\n".join(f"- {h['nombre']}: {h['descripcion']} (usada {h['usos']} veces)" for h in lista))
        nombre = str(args.get("name") or "").strip()
        if a == "use":
            h = habilidades.leer(nombre)
            if not h:
                disponibles = ", ".join(x["nombre"] for x in habilidades.listar()) or "ninguna"
                return Resultado(f"No existe la habilidad «{nombre}». Tienes: {disponibles}.", error=True)
            habilidades.marcar_uso(h["nombre"])
            extra = ""
            archivos = habilidades.archivos_de(h["nombre"])
            if archivos:   # scripts, referencias... que el SKILL.md puede mencionar
                carpeta = Path(h["ruta"]).parent
                extra = ("\n\n## Archivos de esta habilidad (léelos o ejecútalos cuando los pasos los mencionen)\n"
                         + "\n".join(f"- {carpeta / a}" for a in archivos))
            return Resultado(f"# Habilidad {h['nombre']}\n{h['descripcion']}\n\n{h['cuerpo']}{extra}",
                             vista={"habilidad": {"nombre": h["nombre"], "accion": "use", "descripcion": h["descripcion"]}})
        if a == "save":
            try:
                r = habilidades.guardar(nombre, str(args.get("description") or ""), str(args.get("instructions") or ""))
            except ValueError as e:
                return Resultado(f"Error: {e}", error=True)
            verbo = "Aprendida" if r["nueva"] else "Actualizada"
            return Resultado(f"{verbo} la habilidad «{r['nombre']}» ({r['ruta']}). La verás en la lista de habilidades "
                             f"de las próximas conversaciones.",
                             vista={"habilidad": {"nombre": r["nombre"], "accion": "save", "nueva": r["nueva"],
                                                  "descripcion": str(args.get("description") or "")[:300]}})
        if a == "import":
            origen = str(args.get("path") or "").strip()
            if not origen:
                return Resultado("Error: falta path (el SKILL.md, la carpeta o el enlace).", error=True)
            if not origen.startswith(("http://", "https://")):
                origen = str(ctx.ruta(origen))
            try:
                r = habilidades.importar(origen, nombre)
            except Exception as e:
                return Resultado(f"Error: no he podido importarla: {e}", error=True)
            verbo = "Instalada" if r["nueva"] else "Actualizada"
            extra = f" con {len(r['archivos'])} archivo(s) de apoyo" if r["archivos"] else ""
            return Resultado(f"{verbo} la habilidad «{r['nombre']}»{extra}: {r['descripcion']}. Está en {r['ruta']} y la "
                             f"verás en la lista de habilidades de las próximas conversaciones.",
                             vista={"habilidad": {"nombre": r["nombre"], "accion": "import", "nueva": r["nueva"],
                                                  "descripcion": r["descripcion"][:300]}})
        return Resultado("Error: action debe ser use, save, list o import.", error=True)


class Recordar(Herramienta):
    nombre = "recall"
    descripcion = (
        "Search your past conversations with this user (desktop app, phone and terminal; not the current one). Use it "
        "when the user mentions something from before ('lo que hicimos ayer', 'el router del otro día', 'qué te dije "
        "de...', 'como la otra vez') or when earlier work would help. query = a few key words (names, files, topics), "
        "not a sentence. days = only the last N days (optional). Returns the best matching snippets with the date and "
        "title of each conversation. Do not invent what is not in the results."
    )
    parametros = {
        "type": "object",
        "properties": {
            "query": {"type": "string"},
            "days": {"type": "integer", "description": "Only conversations from the last N days."},
            "limit": {"type": "integer", "description": "Max conversations (default 6)."},
        },
        "required": ["query"],
    }

    def ejecutar(self, args, ctx: Contexto) -> Resultado:
        from .. import historial
        q = str(args.get("query") or "").strip()
        if not q:
            return Resultado("Error: falta query.", error=True)
        try:
            dias = int(args["days"]) if args.get("days") else None
            limite = int(args.get("limit") or 6)
        except (TypeError, ValueError):
            dias, limite = None, 6
        res = historial.buscar(q, dias, limite, excluir=ctx.datos.get("sesion_id"))
        vista = [{"id": g["id"], "titulo": g["titulo"], "fecha": g["fecha"], "fragmentos": g["fragmentos"]} for g in res]
        return Resultado(historial.como_texto(res), vista={"recuerdos": vista})


HERRAMIENTAS = [ListaTareas(), Preguntar(), Memoria(), Habilidad(), Recordar()]
