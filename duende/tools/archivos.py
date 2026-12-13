"""Herramientas de archivos: leer, escribir, editar, listar, buscar archivos y buscar texto."""
from __future__ import annotations

import base64
import difflib
import fnmatch
import os
import re
import shutil
import subprocess
from pathlib import Path

from .base import Contexto, Herramienta, Resultado, recortar

IGNORAR = {".git", "node_modules", ".venv", "venv", "__pycache__", ".godot", ".gradle", "build", "dist",
           ".next", ".cache", ".idea", ".vs", "target", ".mypy_cache", ".pytest_cache", "$RECYCLE.BIN"}
IMAGENES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
            ".webp": "image/webp", ".bmp": "image/bmp"}


def leer_texto(ruta: Path) -> tuple[str, str]:
    """Devuelve (texto, salto_de_linea). Prueba utf-8 y luego latin-1."""
    datos = ruta.read_bytes()
    for cod in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            texto = datos.decode(cod)
            break
        except UnicodeDecodeError:
            continue
    salto = "\r\n" if "\r\n" in texto else "\n"
    return texto, salto


def es_binario(ruta: Path) -> bool:
    try:
        with open(ruta, "rb") as f:
            trozo = f.read(8192)
        return b"\x00" in trozo
    except OSError:
        return False


def diff(antes: str, despues: str, nombre: str) -> tuple[str, int, int]:
    lineas = list(difflib.unified_diff(antes.splitlines(), despues.splitlines(), nombre, nombre, lineterm="", n=2))
    mas = sum(1 for l in lineas if l.startswith("+") and not l.startswith("+++"))
    menos = sum(1 for l in lineas if l.startswith("-") and not l.startswith("---"))
    return "\n".join(lineas), mas, menos


class LeerArchivo(Herramienta):
    nombre = "read_file"
    descripcion = (
        "Read a file from disk. Returns numbered lines (cat -n style). For big files use offset/limit. "
        "Images (png/jpg/webp/gif/bmp) are returned so you can see them. PDFs and DOCX are converted to text. "
        "XLSX spreadsheets come cell by cell (fila 12 | C: valor), with merged cells repeated: use sheet= and range= for big "
        "books. To answer questions about a spreadsheet, read the file this way instead of looking at it on screen. "
        "You must read a file before editing or overwriting it."
    )
    parametros = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "File path, absolute or relative to the working directory."},
            "offset": {"type": "integer", "description": "First line to read (1-based). Optional."},
            "limit": {"type": "integer", "description": "Number of lines to read. Optional, default 2000."},
            "sheet": {"type": "string", "description": "Excel only: sheet name (or part of it)."},
            "range": {"type": "string", "description": "Excel only: cell range like A1:H40."},
        },
        "required": ["path"],
    }

    def ejecutar(self, args, ctx: Contexto) -> Resultado:
        ruta = ctx.ruta(args["path"])
        if not ruta.exists():
            padre = ruta.parent
            sugerencia = ""
            if padre.exists():
                parecidos = difflib.get_close_matches(ruta.name, [p.name for p in padre.iterdir()], n=3)
                if parecidos:
                    sugerencia = " ¿Quizá: " + ", ".join(str(padre / p) for p in parecidos) + "?"
            return Resultado(f"Error: no existe {ruta}.{sugerencia}", error=True)
        if ruta.is_dir():
            return Resultado(f"Error: {ruta} es una carpeta. Usa list_dir.", error=True)
        ext = ruta.suffix.lower()
        ctx.datos.setdefault("leidos", set()).add(str(ruta))
        if ext in IMAGENES:
            if not ctx.vision:
                return Resultado(f"Imagen {ruta} ({ruta.stat().st_size} bytes). Este modelo no tiene visión activada.")
            b64 = base64.b64encode(ruta.read_bytes()).decode()
            return Resultado(f"Imagen {ruta}", imagenes=[f"data:{IMAGENES[ext]};base64,{b64}"])
        if ext == ".pdf":
            return self._pdf(ruta)
        if ext == ".docx":
            return self._docx(ruta)
        if ext in (".xlsx", ".xlsm"):
            return self._xlsx(ruta, args.get("sheet"), args.get("range"))
        if es_binario(ruta):
            return Resultado(f"Error: {ruta} es binario ({ruta.stat().st_size} bytes); no se puede leer como texto.", error=True)
        texto, _ = leer_texto(ruta)
        lineas = texto.splitlines()
        ini = max(1, int(args.get("offset") or 1))
        lim = int(args.get("limit") or 2000)
        trozo = lineas[ini - 1: ini - 1 + lim]
        if not lineas:
            return Resultado(f"(archivo vacío: {ruta})")
        salida = "\n".join(f"{i:>6}\t{l[:2000]}" for i, l in enumerate(trozo, start=ini))
        resto = len(lineas) - (ini - 1 + len(trozo))
        if resto > 0:
            salida += f"\n\n[{resto} líneas más. Total {len(lineas)}. Usa offset={ini + len(trozo)} para seguir.]"
        return Resultado(salida)

    def _pdf(self, ruta):
        try:
            from pypdf import PdfReader
        except ImportError:
            return Resultado("Error: falta pypdf para leer PDF.", error=True)
        r = PdfReader(str(ruta))
        partes = [f"--- página {i + 1} ---\n{(p.extract_text() or '').strip()}" for i, p in enumerate(r.pages)]
        return Resultado(f"PDF {ruta} ({len(r.pages)} páginas)\n" + "\n".join(partes))

    def _docx(self, ruta):
        import zipfile
        with zipfile.ZipFile(ruta) as z:
            xml = z.read("word/document.xml").decode("utf-8", "ignore")
        xml = re.sub(r"</w:p>", "\n", xml)
        return Resultado(re.sub(r"<[^>]+>", "", xml))

    def _xlsx(self, ruta, hoja: str | None = None, rango: str | None = None):
        try:
            from .hojas import leer_xlsx
        except ImportError:
            return Resultado("Error: falta openpyxl para leer Excel.", error=True)
        try:
            return Resultado(leer_xlsx(ruta, hoja, rango))
        except ValueError as e:
            return Resultado(f"Error: {e}", error=True)


class EscribirArchivo(Herramienta):
    nombre = "write_file"
    descripcion = (
        "Create a new file or completely overwrite an existing one with the given content. Creates missing folders. "
        "To change part of an existing file prefer edit_file. Overwriting requires reading the file first."
    )
    parametros = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "File path."},
            "content": {"type": "string", "description": "Full content of the file."},
        },
        "required": ["path", "content"],
    }

    def resumen(self, args):
        n = str(args.get("content", "")).count("\n") + 1
        return f"{args.get('path', '')}  ({n} líneas)"

    def ejecutar(self, args, ctx: Contexto) -> Resultado:
        ruta = ctx.ruta(args["path"])
        if (msg := ctx.puede_escribir(ruta)):
            return Resultado("Error: " + msg, error=True)
        contenido = args.get("content", "")
        antes = ""
        if ruta.exists():
            if ruta.is_dir():
                return Resultado(f"Error: {ruta} es una carpeta.", error=True)
            if str(ruta) not in ctx.datos.get("leidos", set()):
                return Resultado(f"Error: {ruta} ya existe y no lo has leído. Léelo con read_file antes de sobrescribirlo.", error=True)
            antes, salto = leer_texto(ruta)
            if salto == "\r\n" and "\r\n" not in contenido:
                contenido = contenido.replace("\n", "\r\n")
            if ctx.copias:
                ctx.copias.guardar(ruta)
        elif ctx.copias:
            ctx.copias.guardar_nuevo(ruta)
        ruta.parent.mkdir(parents=True, exist_ok=True)
        with open(ruta, "w", encoding="utf-8", newline="") as f:
            f.write(contenido)
        ctx.datos.setdefault("leidos", set()).add(str(ruta))
        d, mas, menos = diff(antes, contenido, ruta.name)
        accion = "Sobrescrito" if antes else "Creado"
        return Resultado(f"{accion} {ruta} ({contenido.count(chr(10)) + 1} líneas).",
                         vista={"diff": d, "mas": mas, "menos": menos})


class EditarArchivo(Herramienta):
    nombre = "edit_file"
    descripcion = (
        "Replace an exact piece of text in a file. old_string must match the file exactly (including indentation) "
        "and be unique unless replace_all is true. Read the file first. For several changes call it several times."
    )
    parametros = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "File path."},
            "old_string": {"type": "string", "description": "Exact text to replace."},
            "new_string": {"type": "string", "description": "Replacement text."},
            "replace_all": {"type": "boolean", "description": "Replace every occurrence. Default false."},
        },
        "required": ["path", "old_string", "new_string"],
    }

    def ejecutar(self, args, ctx: Contexto) -> Resultado:
        ruta = ctx.ruta(args["path"])
        if (msg := ctx.puede_escribir(ruta)):
            return Resultado("Error: " + msg, error=True)
        if not ruta.exists():
            return Resultado(f"Error: no existe {ruta}. Para crearlo usa write_file.", error=True)
        if str(ruta) not in ctx.datos.get("leidos", set()):
            return Resultado(f"Error: lee {ruta} con read_file antes de editarlo.", error=True)
        viejo, nuevo = args.get("old_string", ""), args.get("new_string", "")
        if viejo == nuevo:
            return Resultado("Error: old_string y new_string son iguales.", error=True)
        texto, salto = leer_texto(ruta)
        if salto == "\r\n":
            viejo = viejo.replace("\r\n", "\n").replace("\n", "\r\n")
            nuevo = nuevo.replace("\r\n", "\n").replace("\n", "\r\n")
        if not viejo:
            return Resultado("Error: old_string está vacío.", error=True)
        n = texto.count(viejo)
        aviso = ""
        if n == 0 and not args.get("replace_all"):
            exacto = self._flexible(texto, viejo, salto)
            if exacto:   # solo cambiaban espacios al final o los números de línea copiados de read_file
                viejo, n = exacto, 1
                aviso = " (old_string no era exacto: lo he encajado ignorando espacios finales/números de línea)"
                nuevo = self._quitar_numeros(nuevo, salto)
        if n == 0:
            return Resultado("Error: old_string no aparece en el archivo." + self._pista(texto, viejo), error=True)
        if n > 1 and not args.get("replace_all"):
            return Resultado(f"Error: old_string aparece {n} veces. Añade más líneas alrededor para que sea único, o usa replace_all=true.", error=True)
        despues = texto.replace(viejo, nuevo) if args.get("replace_all") else texto.replace(viejo, nuevo, 1)
        if ctx.copias:
            ctx.copias.guardar(ruta)
        with open(ruta, "w", encoding="utf-8", newline="") as f:
            f.write(despues)
        d, mas, menos = diff(texto, despues, ruta.name)
        return Resultado(f"Editado {ruta} ({n if args.get('replace_all') else 1} cambio(s), +{mas} -{menos}){aviso}.",
                         vista={"diff": d, "mas": mas, "menos": menos})

    _NUM = re.compile(r"^\s*\d+\t")

    @classmethod
    def _quitar_numeros(cls, t: str, salto: str) -> str:
        """Quita los «  12\t» que el modelo copia de read_file, si TODAS las líneas los llevan."""
        lineas = t.split(salto)
        if lineas and all(cls._NUM.match(l) for l in lineas if l.strip()) and any(l.strip() for l in lineas):
            return salto.join(cls._NUM.sub("", l, count=1) for l in lineas)
        return t

    @classmethod
    def _flexible(cls, texto: str, viejo: str, salto: str) -> str | None:
        """Busca viejo comparando línea a línea sin espacios finales. Devuelve el trozo exacto si encaja en un solo sitio."""
        buscado = [l.rstrip() for l in cls._quitar_numeros(viejo, salto).split(salto)]
        while buscado and not buscado[-1]:
            buscado.pop()
        while buscado and not buscado[0]:
            buscado.pop(0)
        if not buscado:
            return None
        lineas = texto.split(salto)
        limpias = [l.rstrip() for l in lineas]
        k = len(buscado)
        sitios = [i for i in range(len(lineas) - k + 1) if limpias[i:i + k] == buscado]
        if len(sitios) != 1:
            return None
        i = sitios[0]
        return salto.join(lineas[i:i + k])

    @staticmethod
    def _pista(texto: str, viejo: str) -> str:
        lineas = texto.splitlines()
        primera = next((l for l in viejo.splitlines() if l.strip()), "").strip()
        if not primera:
            return ""
        candidatos = difflib.get_close_matches(primera, [l.strip() for l in lineas], n=1, cutoff=0.6)
        if not candidatos:
            return " Vuelve a leer el archivo: puede haber cambiado."
        for i, l in enumerate(lineas):
            if l.strip() == candidatos[0]:
                ini, fin = max(0, i - 2), min(len(lineas), i + 6)
                trozo = "\n".join(f"{j + 1:>6}\t{lineas[j]}" for j in range(ini, fin))
                return f" Lo más parecido está cerca de la línea {i + 1}:\n{trozo}\nCopia el texto exacto (espacios incluidos)."
        return ""


class ListarCarpeta(Herramienta):
    nombre = "list_dir"
    descripcion = "List a folder as a tree (folders first, with file sizes). Skips .git, node_modules, venvs and caches."
    parametros = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "Folder. Default: working directory."},
            "depth": {"type": "integer", "description": "Levels to show, 1-4. Default 2."},
        },
        "required": [],
    }

    def ejecutar(self, args, ctx: Contexto) -> Resultado:
        ruta = ctx.ruta(args.get("path") or ".")
        if not ruta.exists():
            return Resultado(f"Error: no existe {ruta}", error=True)
        if ruta.is_file():
            return Resultado(f"{ruta} es un archivo ({tam(ruta.stat().st_size)}).")
        prof = max(1, min(4, int(args.get("depth") or 2)))
        lineas, cuenta = [f"{ruta}{os.sep}"], [0]

        def recorrer(p: Path, nivel: int, pref: str):
            try:
                hijos = sorted(p.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))
            except (PermissionError, OSError):
                lineas.append(pref + "  (sin permiso)")
                return
            for h in hijos:
                if cuenta[0] >= 400:
                    return
                cuenta[0] += 1
                if h.is_dir():
                    if h.name in IGNORAR:
                        lineas.append(f"{pref}  {h.name}/ (omitida)")
                        continue
                    lineas.append(f"{pref}  {h.name}/")
                    if nivel < prof:
                        recorrer(h, nivel + 1, pref + "  ")
                else:
                    try:
                        lineas.append(f"{pref}  {h.name}  ({tam(h.stat().st_size)})")
                    except OSError:
                        lineas.append(f"{pref}  {h.name}")

        recorrer(ruta, 1, "")
        if cuenta[0] >= 400:
            lineas.append("[... cortado en 400 entradas; usa una carpeta más concreta o find_files]")
        return Resultado("\n".join(lineas))


class BuscarArchivos(Herramienta):
    nombre = "find_files"
    descripcion = "Find files by name with a glob pattern like '**/*.py' or '*report*'. Newest first, max 200."
    parametros = {
        "type": "object",
        "properties": {
            "pattern": {"type": "string", "description": "Glob pattern. Use ** for subfolders."},
            "path": {"type": "string", "description": "Folder to search in. Default: working directory."},
        },
        "required": ["pattern"],
    }

    def ejecutar(self, args, ctx: Contexto) -> Resultado:
        base = ctx.ruta(args.get("path") or ".")
        patron = args["pattern"].replace("\\", "/")
        if not base.exists():
            return Resultado(f"Error: no existe {base}", error=True)
        if "/" not in patron and not patron.startswith("**"):
            patron = "**/" + patron
        encontrados = []
        for raiz, dirs, archivos in os.walk(base):
            dirs[:] = [d for d in dirs if d not in IGNORAR]
            rel_raiz = os.path.relpath(raiz, base).replace("\\", "/")
            for a in archivos:
                rel = a if rel_raiz == "." else f"{rel_raiz}/{a}"
                if fnmatch.fnmatch(rel, patron) or (patron.startswith("**/") and fnmatch.fnmatch(rel, patron[3:])):
                    p = Path(raiz) / a
                    try:
                        encontrados.append((p.stat().st_mtime, p))
                    except OSError:
                        pass
            if len(encontrados) > 5000:
                break
        if not encontrados:
            return Resultado(f"No hay archivos que coincidan con {args['pattern']} en {base}.")
        encontrados.sort(reverse=True)
        lista = "\n".join(str(p) for _, p in encontrados[:200])
        extra = f"\n[{len(encontrados) - 200} más]" if len(encontrados) > 200 else ""
        return Resultado(lista + extra)


class BuscarTexto(Herramienta):
    nombre = "grep"
    descripcion = (
        "Search text inside files with a regular expression (ripgrep). Returns file:line:text. "
        "Use glob to filter files (e.g. '*.ts'), files_only to get only file names."
    )
    parametros = {
        "type": "object",
        "properties": {
            "pattern": {"type": "string", "description": "Regular expression."},
            "path": {"type": "string", "description": "File or folder. Default: working directory."},
            "glob": {"type": "string", "description": "Only files matching this glob, e.g. '*.py'."},
            "ignore_case": {"type": "boolean", "description": "Case insensitive."},
            "context": {"type": "integer", "description": "Lines of context around each match."},
            "files_only": {"type": "boolean", "description": "Return only the names of matching files."},
        },
        "required": ["pattern"],
    }

    def ejecutar(self, args, ctx: Contexto) -> Resultado:
        base = ctx.ruta(args.get("path") or ".")
        if not base.exists():
            return Resultado(f"Error: no existe {base}", error=True)
        rg = shutil.which("rg")
        if rg:
            cmd = [rg, "--no-heading", "-n", "--color", "never", "-M", "400", "--max-columns-preview"]
            if args.get("ignore_case"):
                cmd.append("-i")
            if args.get("files_only"):
                cmd.append("-l")
            if args.get("context"):
                cmd += ["-C", str(int(args["context"]))]
            if args.get("glob"):
                cmd += ["-g", args["glob"]]
            cmd += ["-e", args["pattern"], str(base)]
            try:
                p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
            except subprocess.TimeoutExpired:
                return Resultado("Error: la búsqueda tardó más de 60 s; acota la carpeta o el glob.", error=True)
            if p.returncode == 2 and not p.stdout:
                return Resultado("Error: " + p.stderr.strip()[:500], error=True)
            salida = p.stdout.strip()
        else:
            salida = self._python(base, args)
        if not salida:
            return Resultado(f"Sin coincidencias para /{args['pattern']}/ en {base}.")
        lineas = salida.splitlines()
        if len(lineas) > 300:
            salida = "\n".join(lineas[:300]) + f"\n[... {len(lineas) - 300} líneas más; acota la búsqueda]"
        return Resultado(salida)

    def _python(self, base: Path, args) -> str:
        flags = re.I if args.get("ignore_case") else 0
        try:
            rx = re.compile(args["pattern"], flags)
        except re.error as e:
            return f"Error en la expresión: {e}"
        archivos = [base] if base.is_file() else []
        if base.is_dir():
            for raiz, dirs, nombres in os.walk(base):
                dirs[:] = [d for d in dirs if d not in IGNORAR]
                for n in nombres:
                    if not args.get("glob") or fnmatch.fnmatch(n, args["glob"]):
                        archivos.append(Path(raiz) / n)
        res = []
        for a in archivos:
            if es_binario(a):
                continue
            try:
                texto, _ = leer_texto(a)
            except OSError:
                continue
            for i, l in enumerate(texto.splitlines(), 1):
                if rx.search(l):
                    if args.get("files_only"):
                        res.append(str(a))
                        break
                    res.append(f"{a}:{i}:{l[:400]}")
            if len(res) > 1000:
                break
        return "\n".join(res)


def tam(n: int) -> str:
    for u in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.0f} {u}" if u == "B" else f"{n:.1f} {u}"
        n /= 1024
    return f"{n:.1f} TB"


HERRAMIENTAS = [LeerArchivo(), EscribirArchivo(), EditarArchivo(), ListarCarpeta(), BuscarArchivos(), BuscarTexto()]
