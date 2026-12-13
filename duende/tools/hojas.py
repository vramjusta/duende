"""Leer hojas de cálculo sin perder las columnas.

Una tabla como un horario no se puede leer bien aplanada ni a ojo desde una captura: hay grupos uno al lado del otro,
celdas combinadas (una clase de dos horas, un título que ocupa varias columnas) y filas vacías. Aquí cada valor sale
con su celda (C12), el contenido de las celdas combinadas se repite en todas las casillas que ocupan y cada fila
recuerda la cabecera de su columna cuando la hay.
"""
from __future__ import annotations

from pathlib import Path

MAX_CELDA = 90
MAX_LINEAS = 900


def _texto(v) -> str:
    if v is None:
        return ""
    if hasattr(v, "strftime"):
        return v.strftime("%Y-%m-%d %H:%M").replace(" 00:00", "") if hasattr(v, "hour") else v.strftime("%Y-%m-%d")
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    t = " ".join(str(v).split())
    return t[:MAX_CELDA] + ("…" if len(t) > MAX_CELDA else "")


def _rejilla(ws, rango: str | None):
    """{(fila, col): texto} con las celdas combinadas ya repartidas."""
    from openpyxl.utils import range_boundaries
    if rango:
        c1, f1, c2, f2 = range_boundaries(rango.upper())
    else:
        c1, f1, c2, f2 = ws.min_column, ws.min_row, ws.max_column, ws.max_row
    celdas: dict[tuple[int, int], str] = {}
    for fila in ws.iter_rows(min_row=f1, max_row=f2, min_col=c1, max_col=c2):
        for c in fila:
            t = _texto(c.value)
            if t:
                celdas[(c.row, c.column)] = t
    for m in ws.merged_cells.ranges:
        v = _texto(ws.cell(m.min_row, m.min_col).value)
        if not v:
            continue
        for r in range(m.min_row, m.max_row + 1):
            for col in range(m.min_col, m.max_col + 1):
                if f1 <= r <= f2 and c1 <= col <= c2:
                    celdas[(r, col)] = v
    return celdas, (c1, f1, c2, f2)


def leer_xlsx(ruta: Path, hoja: str | None = None, rango: str | None = None) -> str:
    import openpyxl
    from openpyxl.utils import get_column_letter
    wb = openpyxl.load_workbook(ruta, data_only=True)   # data_only: el resultado de las fórmulas, no la fórmula
    hojas = [ws for ws in wb.worksheets if ws.max_row > 1 or ws.max_column > 1 or ws["A1"].value is not None]
    if hoja:
        elegida = next((ws for ws in wb.worksheets if ws.title.lower() == hoja.lower()), None) or \
                  next((ws for ws in wb.worksheets if hoja.lower() in ws.title.lower()), None)
        if elegida is None:
            raise ValueError(f"no hay hoja «{hoja}». Hojas: " + ", ".join(ws.title for ws in wb.worksheets))
        hojas = [elegida]
    salida = []
    if not hoja and len(hojas) > 1:
        salida.append(f"Libro con {len(hojas)} hojas. Para leer una sola usa sheet='nombre' (y range='A1:H40' si es grande):")
        for ws in hojas:
            celdas, _ = _rejilla(ws, None)
            primero = next((v for _, v in sorted(celdas.items())), "")
            salida.append(f"- «{ws.title}» ({ws.dimensions}): {primero[:80]}")
        salida.append("")
        hojas = hojas[:1]
        salida.append(f"Te enseño la primera, «{hojas[0].title}»:")
    try:   # ¿hay fórmulas? entonces los valores son los de la última vez que se guardó
        wf = openpyxl.load_workbook(ruta, data_only=False)
    except Exception:
        wf = None
    for ws in hojas:
        celdas, (c1, f1, c2, f2) = _rejilla(ws, rango)
        if wf is not None:
            n = sum(1 for fila in wf[ws.title].iter_rows() for c in fila if isinstance(c.value, str) and c.value.startswith("="))
            if n:
                salida.append(f"(Ojo: esta hoja tiene {n} fórmulas. Los valores son los que tenía al guardarse por última vez; "
                              "si dependen de una casilla como «semana» o una fecha, avisa al usuario de qué valor tenía.)")
        salida.append(f"=== hoja «{ws.title}» {get_column_letter(c1)}{f1}:{get_column_letter(c2)}{f2} · "
                      f"cada valor con su celda; las combinadas se repiten en todas sus casillas ===")
        lineas = 0
        for r in range(f1, f2 + 1):
            fila = [(col, celdas[(r, col)]) for col in range(c1, c2 + 1) if (r, col) in celdas]
            if not fila:
                continue
            # fila con los mismos valores seguidos (combinada horizontal): se compacta «C-F: x»
            trozos, k = [], 0
            while k < len(fila):
                col, v = fila[k]
                fin = k
                while fin + 1 < len(fila) and fila[fin + 1][1] == v and fila[fin + 1][0] == fila[fin][0] + 1:
                    fin += 1
                nombre = get_column_letter(col) + (f"-{get_column_letter(fila[fin][0])}" if fin > k else "")
                trozos.append(f"{nombre}: {v}")
                k = fin + 1
            salida.append(f"fila {r} | " + " | ".join(trozos))
            lineas += 1
            if lineas >= MAX_LINEAS:
                salida.append(f"[… hoja cortada: pide un rango, por ejemplo range='A{r + 1}:{get_column_letter(c2)}{f2}']")
                break
    return "\n".join(salida)
