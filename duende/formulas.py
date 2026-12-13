"""Fórmulas LaTeX ($x^2$, $$\\frac{a}{b}$$, \\(...\\), \\[...\\]) convertidas a texto Unicode para la terminal.

Los modelos escriben las ecuaciones en LaTeX, que en una terminal se ve como «\\frac{\\alpha}{2}». Esto lo pasa a
«α⁄2», «x²», «√(b²−4ac)», «∑ᵢ₌₁ⁿ», etc. No pretende ser un motor de LaTeX: cubre lo que sale en respuestas normales
(griego, operadores, fracciones, raíces, índices, sumas e integrales, \\text, \\mathbb) y deja lo demás tal cual.
Nunca toca el código (``` y `...`) ni importes como «$5 y $10».
"""
from __future__ import annotations

import re

GRIEGO = {
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "epsilon": "ε", "varepsilon": "ε", "zeta": "ζ",
    "eta": "η", "theta": "θ", "vartheta": "ϑ", "iota": "ι", "kappa": "κ", "lambda": "λ", "mu": "μ", "nu": "ν",
    "xi": "ξ", "pi": "π", "varpi": "ϖ", "rho": "ρ", "varrho": "ϱ", "sigma": "σ", "varsigma": "ς", "tau": "τ",
    "upsilon": "υ", "phi": "φ", "varphi": "φ", "chi": "χ", "psi": "ψ", "omega": "ω",
    "Gamma": "Γ", "Delta": "Δ", "Theta": "Θ", "Lambda": "Λ", "Xi": "Ξ", "Pi": "Π", "Sigma": "Σ", "Upsilon": "Υ",
    "Phi": "Φ", "Psi": "Ψ", "Omega": "Ω",
}
SIMBOLOS = {
    "times": "×", "cdot": "·", "div": "÷", "pm": "±", "mp": "∓", "leq": "≤", "le": "≤", "geq": "≥", "ge": "≥",
    "neq": "≠", "ne": "≠", "approx": "≈", "equiv": "≡", "sim": "∼", "simeq": "≃", "propto": "∝", "infty": "∞",
    "partial": "∂", "nabla": "∇", "sum": "∑", "prod": "∏", "int": "∫", "iint": "∬", "iiint": "∭", "oint": "∮",
    "to": "→", "rightarrow": "→", "leftarrow": "←", "Rightarrow": "⇒", "Leftarrow": "⇐", "leftrightarrow": "↔",
    "Leftrightarrow": "⇔", "implies": "⇒", "iff": "⇔", "mapsto": "↦", "in": "∈", "notin": "∉", "ni": "∋",
    "subset": "⊂", "subseteq": "⊆", "supset": "⊃", "supseteq": "⊇", "cup": "∪", "cap": "∩", "emptyset": "∅",
    "varnothing": "∅", "forall": "∀", "exists": "∃", "neg": "¬", "lnot": "¬", "land": "∧", "wedge": "∧",
    "lor": "∨", "vee": "∨", "oplus": "⊕", "otimes": "⊗", "circ": "∘", "bullet": "•", "ldots": "…", "dots": "…",
    "cdots": "⋯", "vdots": "⋮", "ddots": "⋱", "angle": "∠", "perp": "⊥", "parallel": "∥", "degree": "°",
    "prime": "′", "hbar": "ℏ", "ell": "ℓ", "Re": "ℜ", "Im": "ℑ", "aleph": "ℵ", "langle": "⟨", "rangle": "⟩",
    "lfloor": "⌊", "rfloor": "⌋", "lceil": "⌈", "rceil": "⌉", "mid": "∣", "quad": "  ", "qquad": "    ",
    ",": " ", ";": " ", ":": " ", "!": "", " ": " ", "{": "{", "}": "}", "%": "%", "$": "$", "_": "_", "&": "&",
    "#": "#", "lim": "lim", "sin": "sin", "cos": "cos", "tan": "tan", "log": "log", "ln": "ln", "exp": "exp",
    "max": "max", "min": "min", "det": "det", "sup": "sup", "inf": "inf", "arcsin": "arcsin", "arccos": "arccos",
    "arctan": "arctan", "sinh": "sinh", "cosh": "cosh", "tanh": "tanh", "mod": "mod", "gcd": "mcd",
    "left": "", "right": "", "big": "", "Big": "", "bigg": "", "Bigg": "", "displaystyle": "", "limits": "",
    "nolimits": "", "\\": "\n",
}
BB = {"R": "ℝ", "N": "ℕ", "Z": "ℤ", "Q": "ℚ", "C": "ℂ", "P": "ℙ", "E": "𝔼"}
SUP = dict(zip("0123456789+-=()niaeoxyhjklmnprstuvwbcdfgABDEGHIJKLMNOPRTUVW",
               "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁿⁱᵃᵉᵒˣʸʰʲᵏˡᵐⁿᵖʳˢᵗᵘᵛʷᵇᶜᵈᶠᵍᴬᴮᴰᴱᴳᴴᴵᴶᴷᴸᴹᴺᴼᴾᴿᵀᵁⱽᵂ"))
SUP.update({"−": "⁻", "·": "˙", "*": "*", "′": "′", "T": "ᵀ"})
SUB = dict(zip("0123456789+-=()aeoxhklmnpstijruv", "₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎ₐₑₒₓₕₖₗₘₙₚₛₜᵢⱼᵣᵤᵥ"))
SUB.update({"−": "₋", "β": "ᵦ", "γ": "ᵧ", "ρ": "ᵨ", "φ": "ᵩ", "χ": "ᵪ"})


def _grupo(s: str, i: int) -> tuple[str, int]:
    """Lee un argumento LaTeX desde s[i]: {…} con llaves anidadas, \\comando o un carácter. Devuelve (texto, fin)."""
    while i < len(s) and s[i] == " ":
        i += 1
    if i >= len(s):
        return "", i
    if s[i] == "{":
        nivel, j = 0, i
        while j < len(s):
            if s[j] == "{" and (j == 0 or s[j - 1] != "\\"):
                nivel += 1
            elif s[j] == "}" and (j == 0 or s[j - 1] != "\\"):
                nivel -= 1
                if nivel == 0:
                    return s[i + 1:j], j + 1
            j += 1
        return s[i + 1:], len(s)
    if s[i] == "\\":
        m = re.match(r"\\([A-Za-z]+|.)", s[i:])
        if m:
            return m.group(0), i + len(m.group(0))
    return s[i], i + 1


def _indice(texto: str, tabla: dict, marca: str) -> str:
    """x² si todo cabe en superíndices/subíndices Unicode; si no, x^(…) o x_(…)."""
    if texto and all(c in tabla for c in texto):
        return "".join(tabla[c] for c in texto)
    return f"{marca}({texto})" if len(texto) > 1 else f"{marca}{texto}"


def _envolver(t: str) -> str:
    t = t.strip()
    return t if len(t) <= 1 or re.fullmatch(r"[\w.]+|\(.*\)", t) else f"({t})"


def latex_a_unicode(s: str) -> str:
    out, i = [], 0
    while i < len(s):
        c = s[i]
        if c == "\\":
            m = re.match(r"\\([A-Za-z]+|.)", s[i:])
            nombre = m.group(1) if m else ""
            i += len(m.group(0)) if m else 1
            if nombre in ("frac", "dfrac", "tfrac"):
                a, i = _grupo(s, i)
                b, i = _grupo(s, i)
                a, b = latex_a_unicode(a), latex_a_unicode(b)
                out.append(f"{_envolver(a)}⁄{_envolver(b)}" if len(a) + len(b) <= 6 else f"{_envolver(a)}/{_envolver(b)}")
            elif nombre == "sqrt":
                raiz = "√"
                if i < len(s) and s[i] == "[":
                    fin = s.find("]", i)
                    n = s[i + 1:fin] if fin > 0 else ""
                    i = fin + 1 if fin > 0 else i
                    raiz = {"3": "∛", "4": "∜"}.get(n.strip(), _indice(n, SUP, "^") + "√")
                a, i = _grupo(s, i)
                a = latex_a_unicode(a)
                out.append(raiz + (a if len(a) == 1 else f"({a})"))
            elif nombre in ("text", "textrm", "textbf", "textit", "mathrm", "mathbf", "mathit", "operatorname",
                            "mbox", "mathsf", "mathtt", "boldsymbol", "bm"):
                a, i = _grupo(s, i)
                out.append(latex_a_unicode(a) if nombre not in ("text", "textrm", "mbox") else a)
            elif nombre in ("mathbb", "Bbb"):
                a, i = _grupo(s, i)
                out.append("".join(BB.get(x, x) for x in a))
            elif nombre in ("hat", "bar", "vec", "dot", "ddot", "tilde", "overline", "widehat", "widetilde"):
                a, i = _grupo(s, i)
                a = latex_a_unicode(a)
                marca = {"hat": "̂", "widehat": "̂", "bar": "̄", "overline": "̅", "vec": "⃗",
                         "dot": "̇", "ddot": "̈", "tilde": "̃", "widetilde": "̃"}[nombre]
                out.append(a + marca if len(a) == 1 else f"({a}){marca}")
            elif nombre in ("begin", "end"):
                _, i = _grupo(s, i)   # \begin{matrix} … \end{matrix}: se queda el contenido
            elif nombre in GRIEGO:
                out.append(GRIEGO[nombre])
            elif nombre in SIMBOLOS:
                out.append(SIMBOLOS[nombre])
            else:
                out.append(nombre)
        elif c in "^_":
            a, i = _grupo(s, i + 1)
            a = latex_a_unicode(a)
            out.append(_indice(a, SUP if c == "^" else SUB, c))
        elif c in "{}":
            i += 1
        elif c == "&":
            out.append(" ")
            i += 1
        elif c == "-":
            out.append("−")
            i += 1
        else:
            out.append(c)
            i += 1
    return re.sub(r"[ \t]{2,}", " ", "".join(out)).strip()


# $$…$$ y \[…\] en bloque; $…$ y \(…\) en línea. El $…$ solo si parece matemáticas (no «$5 y $10»).
_BLOQUE = re.compile(r"\$\$(.+?)\$\$|\\\[(.+?)\\\]", re.S)
_LINEA = re.compile(r"(?<![\\$\w])\$(?!\s)([^$\n]+?)(?<!\s)\$(?![\w$])|\\\((.+?)\\\)")
_PARECE = re.compile(r"[\\^_{}=+]|^[A-Za-z]$|^[A-Za-z]\s*[<>]")
_CODIGO = re.compile(r"```.*?(?:```|\Z)|`[^`\n]*`", re.S)


def convertir(texto: str) -> str:
    """Cambia las fórmulas de un texto markdown por Unicode, sin tocar el código."""
    if "$" not in texto and "\\(" not in texto and "\\[" not in texto:
        return texto
    trozos, ultimo = [], 0
    for m in _CODIGO.finditer(texto):
        trozos.append((False, texto[ultimo:m.start()]))
        trozos.append((True, m.group(0)))
        ultimo = m.end()
    trozos.append((False, texto[ultimo:]))

    def bloque(m):
        # sangrada con espacios duros: con 4 espacios normales el markdown la convertiría en un bloque de código
        f = latex_a_unicode(m.group(1) or m.group(2) or "")
        return "\n\n" + "  \n".join("   " + x.strip() for x in f.splitlines() if x.strip()) + "\n\n"

    def linea(m):
        dentro = m.group(1) if m.group(1) is not None else m.group(2)
        if m.group(1) is not None and not _PARECE.search(dentro):
            return m.group(0)
        return latex_a_unicode(dentro)

    salida = []
    for es_codigo, t in trozos:
        if not es_codigo:
            t = _LINEA.sub(linea, _BLOQUE.sub(bloque, t))
        salida.append(t)
    return "".join(salida)
