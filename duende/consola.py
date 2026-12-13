"""Ventana de terminal VISIBLE que comparten el usuario y Duende.

La lanza tools/shells.py con una consola nueva (CREATE_NEW_CONSOLE). Dentro corre la shell de verdad (PowerShell,
bash, cmd, Python o un programa) con tuberías, y este anfitrión:
  - enseña su salida en la ventana y la copia en un log (Duende lee el log);
  - lo que el usuario escribe en la ventana se lo pasa a la shell y lo apunta en el log (así Duende sabe qué puso);
  - lo que manda Duende (archivos .json en la carpeta de entrada) se lo pasa a la shell y lo enseña en otro color.

    python -m duende.consola --log L --entrada DIR --titulo T -- argv...
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

MARCA = re.compile(r"__DUENDE_FIN_[0-9a-f]{8}__ ?-?\d*\r?\n?")
PREFIJO = "__DUENDE_FIN_"
USUARIO = "⟪usuario⟫ "          # ⟪usuario⟫ : así se marca en el log lo que escribe la persona
CIAN, GRIS, FIN = "\x1b[36m", "\x1b[90m", "\x1b[0m"


def preparar_consola(titulo: str) -> None:
    if os.name == "nt":
        import ctypes
        k = ctypes.windll.kernel32
        k.SetConsoleOutputCP(65001)
        k.SetConsoleCP(65001)
        k.SetConsoleTitleW(titulo)
        os.system("")   # activa los colores ANSI en la consola de Windows
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


class Anfitrion:
    def __init__(self, argv: list[str], log: Path, entrada: Path, salto: str):
        self.log = open(log, "ab", buffering=0)
        self.entrada = entrada
        self.salto = salto
        self.cerrojo = threading.Lock()
        self.pendiente_pantalla = ""
        entorno = os.environ.copy()
        self.proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     bufsize=0, env=entorno)

    # ------------------------------------------------------------ salida
    def apuntar(self, b: bytes) -> None:
        with self.cerrojo:
            self.log.write(b)

    def pantalla(self, texto: str) -> None:
        """Enseña la salida quitando las marcas internas de fin de orden (aunque lleguen partidas)."""
        t = self.pendiente_pantalla + texto
        self.pendiente_pantalla = ""
        # ¿acaba en un trozo de marca sin terminar (sin su salto de línea)? se guarda para la próxima lectura
        i = t.rfind(PREFIJO)
        if i != -1 and "\n" not in t[i:]:
            self.pendiente_pantalla, t = t[i:], t[:i]
        else:
            for k in range(min(len(t), len(PREFIJO) - 1), 0, -1):
                if PREFIJO.startswith(t[-k:]):
                    self.pendiente_pantalla, t = t[-k:], t[:-k]
                    break
        t = MARCA.sub("", t)
        if t:
            sys.stdout.write(t)
            sys.stdout.flush()

    def leer_salida(self) -> None:
        while True:
            b = self.proc.stdout.read1(65536) if hasattr(self.proc.stdout, "read1") else self.proc.stdout.read(4096)
            if not b:
                break
            self.apuntar(b)
            self.pantalla(b.decode("utf-8", "replace"))

    # ----------------------------------------------------------- entrada
    def escribir(self, texto: str) -> None:
        try:
            self.proc.stdin.write(texto.encode("utf-8"))
            self.proc.stdin.flush()
        except OSError:
            pass

    def leer_duende(self) -> None:
        """Órdenes de Duende: archivos NNN.json con {linea, mostrar} en la carpeta de entrada."""
        while self.proc.poll() is None:
            for f in sorted(self.entrada.glob("*.json")):
                try:
                    d = json.loads(f.read_text(encoding="utf-8"))
                    f.unlink()
                except (OSError, ValueError):
                    continue
                if d.get("mostrar"):
                    sys.stdout.write(f"{CIAN}Duende> {d['mostrar']}{FIN}\n")
                    sys.stdout.flush()
                self.escribir(d.get("linea", ""))
            time.sleep(0.1)

    def leer_usuario(self) -> None:
        while self.proc.poll() is None:
            try:
                linea = sys.stdin.readline()
            except (OSError, ValueError):
                break
            if not linea:
                break
            linea = linea.rstrip("\r\n")
            self.apuntar((USUARIO + linea + "\n").encode("utf-8"))
            self.escribir(linea + self.salto)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--log", required=True)
    ap.add_argument("--entrada", required=True)
    ap.add_argument("--titulo", default="Duende · terminal")
    ap.add_argument("--salto", default="\n")
    ap.add_argument("argv", nargs=argparse.REMAINDER)
    a = ap.parse_args()
    argv = a.argv[1:] if a.argv[:1] == ["--"] else a.argv
    preparar_consola(a.titulo)
    sys.stdout.write(f"{GRIS}Terminal compartida con Duende: escribe aquí cuando quieras; Duende ve lo que pasa.{FIN}\n")
    sys.stdout.flush()
    h = Anfitrion(argv, Path(a.log), Path(a.entrada), a.salto.encode().decode("unicode_escape"))
    for f in (h.leer_salida, h.leer_duende):
        threading.Thread(target=f, daemon=True).start()
    threading.Thread(target=h.leer_usuario, daemon=True).start()
    h.proc.wait()
    time.sleep(0.3)
    sys.stdout.write(f"\n{GRIS}[La shell ha terminado (código {h.proc.returncode}). Esta ventana se cierra en 5 s]{FIN}\n")
    sys.stdout.flush()
    time.sleep(5)


if __name__ == "__main__":
    main()
