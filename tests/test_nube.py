"""El cliente con una API en la nube: quita los extras de llama.cpp si los rechazan y reintenta si está saturada."""
import duende.llm as llm
from duende.llm import Cliente


class Resp:
    def __init__(self, codigo, lineas=()):
        self.status_code, self._lineas = codigo, list(lineas)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return b'{"message":"error"}'

    def iter_lines(self):
        return iter(self._lineas)


OK = ['data: {"choices":[{"delta":{"content":"hola"},"finish_reason":"stop"}]}', "data: [DONE]"]


class Http:
    def __init__(self, codigos):
        self.codigos, self.cuerpos = list(codigos), []

    def stream(self, metodo, url, json=None):
        self.cuerpos.append(dict(json))
        c = self.codigos.pop(0)
        return Resp(c, OK if c == 200 else [])


def cliente(codigos):
    c = Cliente("https://ejemplo/v1", "m", api_key="clave")
    c.http = Http(codigos)
    return c


def test_sin_clave_no_es_remoto_y_con_clave_manda_cabecera():
    assert not Cliente("http://127.0.0.1:8094/v1", "m").remoto
    c = Cliente("https://ejemplo/v1", "m", api_key="secreta")
    assert c.remoto and c.cabeceras["Authorization"] == "Bearer secreta"
    assert c.contar_tokens("x" * 300) == 100 and c.modelo_cargado() == ""


def test_400_reintenta_sin_los_extras_de_llama_cpp():
    c = cliente([400, 200])
    r = c.chat([{"role": "user", "content": "x"}], None, presupuesto_pensar=768, presence_penalty=1.5)
    assert r.contenido == "hola"
    primero, segundo = c.http.cuerpos
    assert "thinking_budget_tokens" in primero and "presence_penalty" in primero
    for k in llm.OPCIONALES:
        assert k not in segundo
    # y la siguiente petición ya va sin ellos desde el principio
    c.http.codigos = [200]
    c.chat([{"role": "user", "content": "x"}], None, presupuesto_pensar=768)
    assert "thinking_budget_tokens" not in c.http.cuerpos[-1]


def test_503_espera_y_reintenta(monkeypatch):
    monkeypatch.setattr(llm, "ESPERAS", (0, 0, 0, 0))
    avisos = []
    c = cliente([503, 429, 200])
    r = c.chat([{"role": "user", "content": "x"}], None, al_pensar=avisos.append)
    assert r.contenido == "hola" and len(c.http.cuerpos) == 3
    assert any("saturado" in a for a in avisos)


def test_503_sin_fin_acaba_en_error(monkeypatch):
    monkeypatch.setattr(llm, "ESPERAS", (0, 0))
    c = cliente([503, 503, 503])
    try:
        c.chat([{"role": "user", "content": "x"}], None)
    except llm.ErrorModelo as e:
        assert "503" in str(e)
    else:
        raise AssertionError("debía fallar")
