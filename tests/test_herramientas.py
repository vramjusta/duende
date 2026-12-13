import os
from pathlib import Path

import pytest

from duende.permisos import Copias
from duende.tools import POR_NOMBRE, Contexto


@pytest.fixture
def ctx(tmp_path):
    plataforma = "windows" if os.name == "nt" else "linux"
    return Contexto(cwd=tmp_path, plataforma=plataforma, modo="libre", copias=Copias(tmp_path / ".copias"))


def h(nombre, args, ctx):
    return POR_NOMBRE[nombre].ejecutar(args, ctx)


def test_escribir_leer_editar(ctx, tmp_path):
    r = h("write_file", {"path": "a/b.txt", "content": "hola\nmundo\n"}, ctx)
    assert not r.error and (tmp_path / "a/b.txt").exists()
    r = h("read_file", {"path": "a/b.txt"}, ctx)
    assert "     1\thola" in r.texto
    r = h("edit_file", {"path": "a/b.txt", "old_string": "mundo", "new_string": "duende"}, ctx)
    assert not r.error and r.vista["mas"] == 1
    assert (tmp_path / "a/b.txt").read_text() == "hola\nduende\n"


def test_editar_sin_leer_falla(ctx, tmp_path):
    (tmp_path / "x.py").write_text("a = 1\n")
    r = h("edit_file", {"path": "x.py", "old_string": "a = 1", "new_string": "a = 2"}, ctx)
    assert r.error and "lee" in r.texto.lower()


def test_editar_pista(ctx, tmp_path):
    (tmp_path / "x.py").write_text("def suma(a, b):\n    return a + b\n")
    h("read_file", {"path": "x.py"}, ctx)
    r = h("edit_file", {"path": "x.py", "old_string": "def suma(a,b):", "new_string": "def suma(a, b, c):"}, ctx)
    assert r.error and "línea 1" in r.texto


def test_crlf(ctx, tmp_path):
    (tmp_path / "w.txt").write_bytes(b"uno\r\ndos\r\n")
    h("read_file", {"path": "w.txt"}, ctx)
    r = h("edit_file", {"path": "w.txt", "old_string": "uno\ndos", "new_string": "1\n2"}, ctx)
    assert not r.error
    assert (tmp_path / "w.txt").read_bytes() == b"1\r\n2\r\n"


def test_deshacer(ctx, tmp_path):
    (tmp_path / "d.txt").write_text("original")
    h("read_file", {"path": "d.txt"}, ctx)
    h("write_file", {"path": "d.txt", "content": "cambiado"}, ctx)
    ctx.copias.deshacer()
    assert (tmp_path / "d.txt").read_text() == "original"
    h("write_file", {"path": "nuevo.txt", "content": "x"}, ctx)
    ctx.copias.deshacer()
    assert not (tmp_path / "nuevo.txt").exists()


def test_buscar(ctx, tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src/m.py").write_text("import os\nCLAVE = 42\n")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules/z.py").write_text("CLAVE = 1\n")
    r = h("find_files", {"pattern": "*.py"}, ctx)
    assert "m.py" in r.texto and "node_modules" not in r.texto
    r = h("grep", {"pattern": "CLAVE\\s*="}, ctx)
    assert "m.py" in r.texto
    r = h("list_dir", {}, ctx)
    assert "src/" in r.texto and "(omitida)" in r.texto


def test_terminal_y_cd(ctx, tmp_path):
    (tmp_path / "sub").mkdir()
    r = h("run_command", {"command": "cd sub"}, ctx)
    assert ctx.cwd == (tmp_path / "sub").resolve()
    r = h("run_command", {"command": "echo hola-duende"}, ctx)
    assert "hola-duende" in r.texto and "código de salida 0" in r.texto
    r = h("run_command", {"command": "echo desde-bash", "shell": "bash"}, ctx)
    assert "desde-bash" in r.texto


def test_peligro():
    t = POR_NOMBRE["run_command"]
    assert t.peligro({"command": "Remove-Item -Recurse C:/x"}, None)
    assert t.peligro({"command": "rm -rf build"}, None)
    assert t.peligro({"command": "rm notas.txt"}, None)
    assert not t.peligro({"command": "echo el precio del pan"}, None)
    assert not t.peligro({"command": "git status"}, None)


def test_sandbox(ctx, tmp_path):
    ctx.sandbox = tmp_path / "caja"
    ctx.sandbox.mkdir()
    r = h("write_file", {"path": str(tmp_path / "fuera.txt"), "content": "x"}, ctx)
    assert r.error


def test_memoria(ctx, tmp_path):
    ctx.datos["memoria_ruta"] = tmp_path / "mem.md"
    h("memory", {"action": "add", "text": "Le gusta el café solo"}, ctx)
    assert "café" in h("memory", {"action": "read"}, ctx).texto
    h("memory", {"action": "remove", "text": "café"}, ctx)
    assert "café" not in (tmp_path / "mem.md").read_text(encoding="utf-8")


def test_marcas_de_elementos(tmp_path):
    """Los números de los elementos se pintan en la captura y element=N clica en el centro exacto."""
    from PIL import Image
    from duende.tools.uia import describir, marcar
    lista = [{"tipo": "botón", "nombre": "Guardar", "rect": (100, 100, 200, 140), "centro": (150, 120)},
             {"tipo": "campo de texto", "nombre": "", "rect": (20, 10, 300, 40), "centro": (160, 25)}]
    im = marcar(Image.new("RGB", (400, 300), (30, 30, 30)), lista, escala=1.0)
    assert im.getpixel((100, 120)) == (245, 167, 66)       # borde del recuadro
    im.save(tmp_path / "marcas.png")
    texto = describir("Bloc de notas", lista)
    assert "[1] botón «Guardar»" in texto and "[2] campo de texto" in texto and "element=N" in texto


def test_click_por_elemento_sin_marcas(ctx):
    r = POR_NOMBRE["computer"].ejecutar({"action": "click", "element": 3}, ctx)
    assert r.error and "captura" in r.texto


def test_excel_celda_a_celda(ctx, tmp_path):
    """Un horario con días en columnas y una clase de dos horas combinada: cada valor sale con su columna."""
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Horario G2"
    ws.append(["Horario", "Lunes", "Martes", "Miércoles", "Jueves", "Viernes"])
    ws.append(["08:30", "MAT", None, None, "FIS", "QUI"])
    ws.append(["09:30", None, "ING", None, None, "QUI"])
    ws.merge_cells("E2:E3")   # FIS dura dos horas el jueves
    ws["G1"] = "=1+1"
    wb.save(tmp_path / "h.xlsx")
    r = h("read_file", {"path": "h.xlsx"}, ctx)
    assert "fila 1 | A: Horario | B: Lunes" in r.texto and "E: Jueves" in r.texto
    assert "fila 3 | A: 09:30 | C: ING | E: FIS | F: QUI" in r.texto   # la combinada se repite en la 2.ª hora
    assert "fórmulas" in r.texto
    assert h("read_file", {"path": "h.xlsx", "sheet": "nada"}, ctx).error
