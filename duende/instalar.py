"""`duende instalar`: mira tu equipo, baja el llama.cpp y el modelo que le van y deja los ajustes hechos.

    duende instalar                    elige solo (lo recomendado para tu PC)
    duende instalar --modelo qwen3.5-9b
    duende instalar --carpeta D:\\modelos   (si en C: no hay sitio)
    duende equipo                      solo enseña qué ha detectado y qué elegiría

Todo se baja de sitios oficiales: llama.cpp de GitHub (ggml-org) y los modelos de Hugging Face.
Las descargas se pueden cortar: al volver a ejecutarlo, siguen por donde iban.
"""
from __future__ import annotations

import argparse
import hashlib
import shutil
import sys
import time
import zipfile
from pathlib import Path

import httpx
from rich.console import Console
from rich.progress import BarColumn, DownloadColumn, Progress, TextColumn, TimeRemainingColumn, TransferSpeedColumn
from rich.table import Table

from . import catalogo, config, equipo

# Versión de llama.cpp probada con Duende. Se puede cambiar con --llama bNNNNN.
LLAMA_VERSION = "b13171"
GITHUB = "https://github.com/ggml-org/llama.cpp/releases/download"
HF = "https://huggingface.co"

c = Console(highlight=False)


# ----------------------------------------------------------------- descargas
def _bajar(url: str, destino: Path, titulo: str, tam: int = 0, intentos: int = 8) -> None:
    """Descarga con barra de progreso. Si se corta, sigue desde donde iba (archivo .parte)."""
    if destino.exists() and (not tam or destino.stat().st_size == tam):
        c.print(f"  [green]✓[/] {titulo} (ya estaba)")
        return
    destino.parent.mkdir(parents=True, exist_ok=True)
    parte = destino.with_name(destino.name + ".parte")
    columnas = (TextColumn("  {task.description}"), BarColumn(), DownloadColumn(), TransferSpeedColumn(),
                TimeRemainingColumn())
    with Progress(*columnas, console=c, transient=True) as prog:
        tarea = prog.add_task(titulo, total=tam or None)
        for intento in range(intentos):
            hecho = parte.stat().st_size if parte.exists() else 0
            prog.update(tarea, completed=hecho)
            cabeceras = {"Range": f"bytes={hecho}-"} if hecho else {}
            try:
                with httpx.stream("GET", url, headers=cabeceras, follow_redirects=True,
                                  timeout=httpx.Timeout(30, read=60)) as r:
                    if r.status_code == 416:      # ya estaba entero
                        break
                    r.raise_for_status()
                    if hecho and r.status_code != 206:   # el servidor no deja seguir: desde cero
                        hecho = 0
                    total = int(r.headers.get("content-length", 0)) + hecho
                    if total and not tam:
                        prog.update(tarea, total=total)
                    with open(parte, "ab" if hecho else "wb") as f:
                        for trozo in r.iter_bytes(1 << 20):
                            f.write(trozo)
                            prog.advance(tarea, len(trozo))
                break
            except (httpx.HTTPError, OSError) as e:
                if intento == intentos - 1:
                    raise RuntimeError(f"no he podido bajar {titulo}: {e}") from e
                prog.update(tarea, description=f"{titulo} (reintento {intento + 1}…)")
                time.sleep(min(30, 2 ** intento))
    if tam and parte.stat().st_size != tam:
        raise RuntimeError(f"{titulo}: tamaño raro ({parte.stat().st_size} de {tam} bytes). Vuelve a ejecutarlo.")
    parte.replace(destino)
    c.print(f"  [green]✓[/] {titulo}")


def _sha256(ruta: Path) -> str:
    h = hashlib.sha256()
    with open(ruta, "rb") as f:
        for trozo in iter(lambda: f.read(1 << 24), b""):
            h.update(trozo)
    return h.hexdigest()


def _info_hf(repo: str) -> dict[str, dict]:
    """ruta del archivo -> {"size", "sha256"} del repositorio de Hugging Face."""
    r = httpx.get(f"{HF}/api/models/{repo}/tree/main", params={"recursive": "true"}, timeout=30,
                  follow_redirects=True)
    r.raise_for_status()
    return {f["path"]: {"size": f.get("size", 0), "sha256": (f.get("lfs") or {}).get("oid", "")}
            for f in r.json() if f.get("type") == "file"}


# ----------------------------------------------------------------- llama.cpp
def instalar_llama(backend: str, version: str = LLAMA_VERSION) -> Path:
    """Baja y descomprime llama.cpp para la gráfica de este PC. Devuelve la ruta de llama-server."""
    if not config.ES_WINDOWS:
        exe = shutil.which("llama-server")
        if exe:
            return Path(exe)
        raise RuntimeError("En Linux/Mac instala llama.cpp (https://github.com/ggml-org/llama.cpp) y vuelve a probar.")
    carpeta = config.LLAMA / f"{version}-{backend}"
    exe = carpeta / "llama-server.exe"
    if exe.exists():
        c.print(f"  [green]✓[/] llama.cpp {version} ({backend}) ya estaba")
        return exe
    zips = [f"llama-{version}-bin-win-{backend}-x64.zip"]
    if backend.startswith("cuda"):
        zips.append(f"cudart-llama-bin-win-{backend}-x64.zip")   # las librerías de CUDA, para no instalar el toolkit
    for z in zips:
        destino = config.LLAMA / "descargas" / z
        _bajar(f"{GITHUB}/{version}/{z}", destino, z)
        with zipfile.ZipFile(destino) as zf:
            zf.extractall(carpeta)
        destino.unlink(missing_ok=True)
    # algunos zip traen una carpeta dentro: llama-server.exe a la raíz
    if not exe.exists():
        encontrado = next(carpeta.rglob("llama-server.exe"), None)
        if encontrado is None:
            raise RuntimeError("el zip de llama.cpp no trae llama-server.exe")
        for f in encontrado.parent.iterdir():
            shutil.move(str(f), carpeta / f.name)
    return exe


# ----------------------------------------------------------------- modelo
def instalar_modelo(m: catalogo.Modelo, carpeta: Path, comprobar: bool = True) -> tuple[Path, Path | None]:
    """Baja el modelo (y su visión) a carpeta/<id>/. Devuelve (gguf, mmproj)."""
    info = _info_hf(m.repo)
    destino = carpeta / m.id
    rutas = []
    for a in [*m.archivos, *( [m.mmproj] if m.mmproj else [] )]:
        datos = info.get(a)
        if datos is None:
            raise RuntimeError(f"{m.repo} ya no tiene {a}. Actualiza Duende (git pull) o elige otro modelo.")
        ruta = destino / Path(a).name
        _bajar(f"{HF}/{m.repo}/resolve/main/{a}", ruta, Path(a).name, datos["size"])
        if comprobar and datos["sha256"]:
            marca = ruta.with_name(ruta.name + ".ok")
            if not (marca.exists() and marca.read_text().strip() == datos["sha256"]):
                with c.status(f"  comprobando {ruta.name} (que no se haya bajado mal)…"):
                    bien = _sha256(ruta) == datos["sha256"]
                if not bien:
                    ruta.unlink(missing_ok=True)
                    raise RuntimeError(f"{ruta.name} se bajó mal (no coincide la huella). Vuelve a ejecutarlo.")
                marca.write_text(datos["sha256"])
        rutas.append(ruta)
    gguf = rutas[0]
    mmproj = destino / Path(m.mmproj).name if m.mmproj else None
    return gguf, mmproj


# ----------------------------------------------------------------- pantalla
def enseñar_equipo(eq: equipo.Equipo, rec: equipo.Recomendacion) -> None:
    t = Table(show_header=False, box=None, padding=(0, 2))
    t.add_row("[dim]Sistema[/]", eq.sistema)
    t.add_row("[dim]Memoria del PC[/]", f"{eq.ram_mb / 1024:.0f} GB")
    t.add_row("[dim]Procesador[/]", f"{eq.nucleos} hilos")
    if eq.graficas:
        for g in eq.graficas:
            extra = f" · CUDA {g.cuda:g}" if g.cuda else ""
            t.add_row("[dim]Gráfica[/]", f"{g.nombre} · {g.vram_mb / 1024:.0f} GB{extra}")
    else:
        t.add_row("[dim]Gráfica[/]", "ninguna (irá con el procesador: más lento, pero va)")
    c.print("\n[bold #f5a742]✦ Tu equipo[/]")
    c.print(t)
    m = rec.modelo
    c.print("\n[bold #f5a742]✦ Lo que te va[/]")
    r = Table(show_header=False, box=None, padding=(0, 2))
    r.add_row("[dim]Modelo[/]", f"[bold]{m.nombre}[/] ({m.id}) · {m.gb:.0f} GB de descarga")
    r.add_row("", f"[dim]{m.descripcion}[/]")
    r.add_row("[dim]llama.cpp[/]", f"{LLAMA_VERSION} · {rec.backend}")
    r.add_row("[dim]Contexto[/]", f"{rec.contexto // 1024}k tokens (lo que puede «tener delante» a la vez)")
    r.add_row("[dim]Vigilante[/]", f"apaga el modelo si la gráfica pasa de {rec.vram_limite_mb} MB"
              if rec.vram_limite_mb else "no (solo se mide en gráficas NVIDIA)")
    c.print(r)
    for mot in rec.motivos:
        c.print(f"  [dim]· {mot}[/]")


def instalar_nube(proveedor: str) -> int:
    """Deja Duende usando un proveedor en la nube: comprueba la clave, eliges modelo y se guarda en los ajustes."""
    from . import proveedores
    p = proveedores.PROVEEDORES[proveedor]
    if not proveedores.clave(p):
        c.print(proveedores.explicar_clave(p))
        return 1
    aj = config.Ajustes.cargar()
    try:
        modelo = proveedores.elegir(p, aj.extra.get("modelo_nube", ""))
    except Exception as e:
        c.print(f"[red]No he podido pedir la lista de modelos a {p.nombre}: {e}[/]")
        return 1
    if not modelo:
        return 1
    config.asegurar_carpetas()
    aj = config.Ajustes.cargar()
    aj.proveedor = proveedor
    aj.extra["modelo_nube"] = modelo
    aj.guardar()
    c.print(f"\n[bold green]✓ Listo.[/] Duende usará [bold]{modelo}[/] en la nube de {p.nombre}. Escribe [bold]duende[/].\n"
            f"  (Para volver a un modelo de tu PC: [bold]duende --local[/], o [bold]duende instalar[/].)")
    return 0


def main(argv: list[str] | None = None, solo_mirar: bool = False) -> int:
    ap = argparse.ArgumentParser(prog="duende instalar", description="Baja lo que tu PC necesita para Duende.")
    ap.add_argument("--modelo", help="elegir a mano: " + ", ".join(catalogo.POR_ID))
    ap.add_argument("--carpeta", help=f"dónde guardar los modelos (por defecto {config.MODELOS})")
    ap.add_argument("--backend", choices=["cuda-13.5", "cuda-12.4", "vulkan", "cpu"],
                    help="forzar la versión de llama.cpp (normalmente se elige sola)")
    ap.add_argument("--llama", default=LLAMA_VERSION, help="versión de llama.cpp (bNNNNN)")
    ap.add_argument("--si", action="store_true", help="no preguntar")
    ap.add_argument("--nvidia", action="store_true",
                    help="no bajar nada: usar los modelos gratis de NVIDIA en la nube (para PCs sin gráfica)")
    ap.add_argument("--sin-comprobar", action="store_true", help="no comprobar la huella de los archivos (más rápido)")
    a = ap.parse_args(argv or [])

    if a.nvidia:
        return instalar_nube("nvidia")

    eq = equipo.detectar()
    try:
        rec = equipo.recomendar(eq, a.modelo or "")
    except ValueError as e:
        c.print(f"[red]{e}[/]")
        return 2
    if a.backend:
        rec.backend = a.backend
    enseñar_equipo(eq, rec)
    if solo_mirar:
        return 0

    carpeta = Path(a.carpeta).expanduser().resolve() if a.carpeta else config.MODELOS
    libre = equipo.disco_libre_gb(carpeta)
    hace_falta = rec.modelo.gb + 1.5
    c.print(f"\n  Se guarda en [bold]{carpeta}[/] · libre {libre:.0f} GB · hace falta ~{hace_falta:.0f} GB")
    if libre < hace_falta:
        c.print(f"[red]  No cabe.[/] Libera espacio o usa otra unidad: [bold]duende instalar --carpeta D:\\modelos[/]"
                f"  (o un modelo más pequeño: --modelo {catalogo.MODELOS[-1].id})")
        return 1
    if not a.si and sys.stdin.isatty():
        try:
            resp = input("\n  ¿Lo bajo? [S/n] ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return 1
        if resp not in ("", "s", "si", "sí", "y", "yes"):
            c.print("  Vale, no bajo nada.")
            return 1

    c.print("\n[bold #f5a742]✦ Bajando llama.cpp[/] (el programa que mueve el modelo)")
    try:
        exe = instalar_llama(rec.backend, a.llama)
        c.print(f"\n[bold #f5a742]✦ Bajando {rec.modelo.nombre}[/] (tarda: son {rec.modelo.gb:.0f} GB)")
        gguf, mmproj = instalar_modelo(rec.modelo, carpeta, comprobar=not a.sin_comprobar)
    except (RuntimeError, httpx.HTTPError, zipfile.BadZipFile) as e:
        c.print(f"\n[red]  {e}[/]\n  Puedes volver a ejecutar `duende instalar`: sigue por donde iba.")
        return 1

    config.asegurar_carpetas()
    aj = config.Ajustes.cargar()
    aj.llama_server, aj.gguf = str(exe), str(gguf)
    aj.mmproj = str(mmproj) if mmproj and mmproj.exists() else ""
    aj.contexto, aj.vram_limite_mb = rec.contexto, rec.vram_limite_mb
    if carpeta != config.MODELOS:
        carpetas = aj.extra.setdefault("carpetas_modelos", [])
        if str(carpeta) not in carpetas:
            carpetas.append(str(carpeta))
    aj.guardar()
    c.print(f"\n[bold green]✓ Listo.[/] Abre una terminal y escribe [bold]duende[/]. Ajustes en {config.AJUSTES}")
    return 0
