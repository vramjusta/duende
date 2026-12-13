"""Que la elección de modelo y llama.cpp salga del equipo, también con dos gráficas."""
from duende import equipo
from duende.servidor import limites_mb


def pc(ram_gb, *graficas):
    return equipo.Equipo("windows", ram_gb * 1024, 8, list(graficas))


def nvidia(nombre, gb, capacidad=8.6, cuda=13.5):
    return equipo.Grafica(nombre, "nvidia", gb * 1024, 0, capacidad, cuda)


def test_sin_grafica_y_poca_ram_va_el_pequeno():
    r = equipo.recomendar(pc(8))
    assert r.modelo.id == "qwen3.5-4b" and r.backend == "cpu" and r.vram_limite_mb == 0


def test_portatil_8gb_y_32gb_de_ram_va_el_35b():
    r = equipo.recomendar(pc(32, nvidia("RTX 5060 Laptop", 8, 12.0)))
    assert r.modelo.id == "qwen4-35b" and r.backend == "cuda-13.5" and r.contexto == 131072


def test_16gb_de_ram_y_8_de_grafica_va_el_9b():
    assert equipo.recomendar(pc(16, nvidia("RTX 4060", 8))).modelo.id == "qwen3.5-9b"


def test_amd_usa_vulkan():
    r = equipo.recomendar(pc(32, equipo.Grafica("AMD Radeon RX 7800 XT", "amd", 16 * 1024)))
    assert r.backend == "vulkan" and r.vram_limite_mb == 0


def test_dos_nvidia_se_suman_y_manda_la_mas_antigua():
    eq = pc(32, nvidia("RTX 5060 Laptop", 8, 12.0), nvidia("RTX 2080 Ti", 22, 7.5))
    assert eq.vram_mb == 30 * 1024
    r = equipo.recomendar(eq)
    assert r.modelo.id == "qwen4-35b" and r.contexto == 131072
    assert r.backend == "cuda-13.5"          # la 2080 Ti (7.5) aún entra en CUDA 13
    viejo = pc(32, nvidia("RTX 5060 Laptop", 8, 12.0), nvidia("GTX 1080 Ti", 11, 6.1))
    assert equipo.recomendar(viejo).backend == "cuda-12.4"   # una Pascal obliga a CUDA 12


def test_integrada_intel_no_se_suma_a_la_nvidia():
    eq = pc(32, nvidia("RTX 5060 Laptop", 8, 12.0), equipo.Grafica("Intel Arc 140T", "intel", 18 * 1024))
    assert eq.vram_mb == 8 * 1024


def test_vigilante_un_limite_por_grafica():
    assert limites_mb(7600, [(1000, 8151)]) == [7600]
    assert limites_mb(7600, [(1000, 8151), (500, 22528)]) == [int(8151 * 0.95), int(22528 * 0.95)]
