"""Importar habilidades hechas (SKILL.md, carpeta con scripts, .md suelto) sin reescribirlas.
Las pruebas en el propio proceso usan una carpeta temporal: nunca tocan ~/.duende/habilidades de verdad."""
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))



@pytest.fixture
def hab(tmp_path, monkeypatch):
    from duende import habilidades
    monkeypatch.setattr(habilidades, "CARPETA", tmp_path / "habilidades")
    monkeypatch.setattr(habilidades, "USOS", tmp_path / "habilidades" / "uso.json")
    return habilidades


def skill_de_ejemplo(carpeta: Path) -> Path:
    d = carpeta / "facturas-pdf"
    (d / "scripts").mkdir(parents=True)
    (d / "SKILL.md").write_text("---\nname: facturas-pdf\ndescription: Exportar las facturas del mes a PDF\n---\n\n"
                                "1. Ejecuta `scripts/exportar.py MES`.\n2. Mira reference.md si falla.\n", encoding="utf-8")
    (d / "scripts" / "exportar.py").write_text("print('ok')\n", encoding="utf-8")
    (d / "reference.md").write_text("# Errores típicos\n", encoding="utf-8")
    return d


def test_importar_carpeta_con_scripts_tal_cual(hab, tmp_path):
    d = skill_de_ejemplo(tmp_path / "descargas")
    r = hab.importar(str(d))
    assert r["nombre"] == "facturas-pdf" and r["nueva"] and r["descripcion"] == "Exportar las facturas del mes a PDF"
    assert sorted(r["archivos"]) == ["reference.md", "scripts/exportar.py"]
    instalada = hab.CARPETA / "facturas-pdf"
    assert (instalada / "SKILL.md").read_text(encoding="utf-8") == (d / "SKILL.md").read_text(encoding="utf-8"), "tal cual"
    assert (instalada / "scripts" / "exportar.py").exists()
    lista = hab.listar()
    assert lista[0]["nombre"] == "facturas-pdf" and lista[0]["origen"] == "importada"
    # importar otra vez la actualiza
    assert not hab.importar(str(d / "SKILL.md"))["nueva"]


def test_importar_md_suelto_sin_cabecera(hab, tmp_path):
    f = tmp_path / "Copia de fotos.md"
    f.write_text("# Copiar las fotos del móvil al disco D\n\n1. Conecta el móvil.\n2. robocopy ...\n", encoding="utf-8")
    r = hab.importar(str(f))
    assert r["nombre"] == "copia-de-fotos" and r["descripcion"].startswith("Copiar las fotos")
    texto = (hab.CARPETA / "copia-de-fotos" / "SKILL.md").read_text(encoding="utf-8")
    assert texto.startswith("---\nname: copia-de-fotos\ndescription: Copiar las fotos") and "robocopy" in texto
    assert r["archivos"] == [], "de un .md suelto no se copia nada más de su carpeta"


def test_reimportar_guarda_copia_de_la_anterior(hab, tmp_path):
    d = skill_de_ejemplo(tmp_path / "descargas")
    hab.importar(str(d))
    instalada = hab.CARPETA / "facturas-pdf"
    (instalada / "SKILL.md").write_text("---\nname: facturas-pdf\ndescription: retocada a mano\n---\n\n1. Mis pasos.\n",
                                        encoding="utf-8")
    assert not hab.importar(str(d))["nueva"]
    copia = hab.CARPETA / ".anteriores" / "facturas-pdf" / "SKILL.md"
    assert "retocada a mano" in copia.read_text(encoding="utf-8"), "la que había no se pierde"
    assert "Exportar las facturas" in (instalada / "SKILL.md").read_text(encoding="utf-8")
    assert [h["nombre"] for h in hab.listar()] == ["facturas-pdf"], "la copia no sale en la lista"
    # importar la propia carpeta instalada no la rompe
    r = hab.importar(str(instalada))
    assert sorted(r["archivos"]) == ["reference.md", "scripts/exportar.py"]
    assert (instalada / "scripts" / "exportar.py").exists() and not list(hab.CARPETA.glob(".importando-*"))


def test_carpeta_enorme_con_tope(hab, tmp_path, monkeypatch):
    monkeypatch.setattr(hab, "MAX_ARCHIVOS", 5)
    d = tmp_path / "grande"
    (d / ".git").mkdir(parents=True)
    (d / ".git" / "config").write_text("x")
    (d / "node_modules" / "x").mkdir(parents=True)
    (d / "node_modules" / "x" / "a.js").write_text("x")
    (d / "SKILL.md").write_text("---\nname: grande\ndescription: prueba\n---\n\n1. Paso.\n", encoding="utf-8")
    for i in range(20):
        (d / f"f{i:02}.txt").write_text("x")
    r = hab.importar(str(d))
    assert r["archivos"] == [f"f{i:02}.txt" for i in range(5)]


def test_importar_errores(hab, tmp_path):
    with pytest.raises(ValueError):
        hab.importar(str(tmp_path / "no-existe.md"))
    vacia = tmp_path / "vacia"
    vacia.mkdir()
    with pytest.raises(ValueError):
        hab.importar(str(vacia))


def test_herramienta_import_pide_permiso_y_use_lista_archivos(hab, tmp_path):
    from duende.tools import Contexto
    from duende.tools.varios import Habilidad
    d = skill_de_ejemplo(tmp_path / "descargas")
    ctx = Contexto(cwd=tmp_path / "descargas", plataforma="windows")
    h = Habilidad()
    assert h.peligro({"action": "import", "path": str(d)}, ctx), "instalar una habilidad se confirma"
    r = h.ejecutar({"action": "import", "path": "facturas-pdf"}, ctx)   # ruta relativa a la carpeta de trabajo
    assert not r.error and "Instalada" in r.texto and r.vista["habilidad"]["accion"] == "import"
    u = h.ejecutar({"action": "use", "name": "facturas-pdf"}, ctx)
    assert "scripts/exportar.py" in u.texto.replace("\\", "/") and "Archivos de esta habilidad" in u.texto
    assert h.ejecutar({"action": "import", "path": ""}, ctx).error


