# ✦ Duende

**Un agente de IA que hace cosas en tu ordenador, con un modelo que funciona en tu propio ordenador.**
Sin pagar suscripciones, sin mandar tus archivos a nadie y sin internet para pensar (solo lo usa si le pides buscar algo).

Le hablas como a una persona y él lee y escribe archivos, usa la terminal, busca en internet, maneja el navegador
y hasta mueve el ratón y el teclado:

```
> ordena mi carpeta de Descargas por tipo de archivo
> los tests de mi proyecto fallan, mira por qué y arréglalo
> busca cuál es la última versión de Blender y dime qué trae nuevo
> abre el Bloc de notas y escribe la lista de la compra
```

Lo hice para mi canal de YouTube, [VRAM Justa](https://www.youtube.com/@vramjusta), donde cuento cómo monto IA en
casa con lo que tengo. Los programas que probé (LM Studio, Ollama…) están bien para charlar, pero **no tenían
herramientas para trabajar**. Duende sí.

> ⚠️ Es un proyecto personal, no un producto. Funciona en **Windows 10/11**. Úsalo con cabeza: puede borrar y cambiar
> cosas en tu PC (pregunta antes de lo peligroso, y `/deshacer` devuelve los archivos que tocó).

---

## Instalación (paso a paso)

### 1. Lo que necesitas

| | Mínimo | Recomendado |
|---|---|---|
| Sistema | Windows 10/11 de 64 bits | Windows 11 |
| Memoria (RAM) | 8 GB | 32 GB |
| Gráfica | ninguna (va con el procesador, lento) | NVIDIA de 8 GB o más |
| Disco libre | 5 GB | 40 GB |

No hace falta que la gráfica sea NVIDIA: con AMD o Intel también va (usa Vulkan). Y si no tienes gráfica, va con el
procesador, más despacio.

### 2. Instalar (una sola línea)

Abre **PowerShell** (botón Inicio → escribe «PowerShell») y pega esto:

```powershell
powershell -ExecutionPolicy Bypass -c "irm https://raw.githubusercontent.com/vramjusta/duende/main/instalar.ps1 | iex"
```

El script ([léelo antes](instalar.ps1), son 30 líneas) hace tres cosas:

1. Instala **uv**, que trae su propio Python y no toca el que ya tengas.
2. Instala el comando **`duende`**.
3. Ejecuta **`duende instalar`**, que mira tu ordenador y te dice qué va a bajar antes de hacerlo:

```
✦ Tu equipo
  Memoria del PC   32 GB
  Gráfica          NVIDIA GeForce RTX 5060 Laptop GPU · 8 GB · CUDA 13.5

✦ Lo que te va
  Modelo      Qwen4 35B-A3B (qwen4-35b) · 33 GB de descarga
  llama.cpp   b13171 · cuda-13.5
  Contexto    128k tokens
  Vigilante   apaga el modelo si la gráfica pasa de 7743 MB

  ¿Lo bajo? [S/n]
```

La descarga es grande (de 4 a 33 GB según el modelo). Si se corta, vuelve a ejecutar `duende instalar` y sigue por
donde iba.

### 3. Usarlo

Abre una terminal **nueva** (para que encuentre el comando) y escribe:

```
duende
```

La primera vez tarda un poco en cargar el modelo. Después escribe lo que quieras que haga.

<details>
<summary><b>¿Prefieres instalarlo a mano?</b></summary>

```powershell
# con uv
uv tool install --python 3.12 https://github.com/vramjusta/duende/archive/refs/heads/main.zip
duende instalar

# o clonando el repositorio
git clone https://github.com/vramjusta/duende
cd duende
pip install -e .
duende instalar
```

Si ya tienes llama.cpp y un modelo GGUF, no hace falta `duende instalar`: rellena `llama_server` y `gguf` en
`%USERPROFILE%\.duende\ajustes.json`, o apunta a un servidor que ya tengas en marcha con `duende --url http://127.0.0.1:8080/v1`
(vale cualquiera compatible con la API de OpenAI, también el de LM Studio).
</details>

---

## Qué modelo se pone en tu PC

`duende instalar` suma la memoria de tu PC y la de tu gráfica y elige el más grande que cabe:

| Modelo | Descarga | Hace falta (RAM + gráfica) | Para qué |
|---|---|---|---|
| **Qwen4 35B-A3B** | 33 GB | 36 GB o más (p. ej. 32 GB + 8 GB) | El bueno. Es de «mezcla de expertos»: de 35B solo trabajan 3B por palabra, así que va rápido aunque no quepa entero en la gráfica |
| **Qwen3.5 9B** | 6 GB | 12 GB | Cabe entero en una gráfica de 8 GB. Bien para tareas normales |
| **Qwen3.5 4B** | 4 GB | 6 GB | Para equipos justos o sin gráfica. Cosas sencillas |

Todos son los oficiales de Qwen (Alibaba), en GGUF de [unsloth](https://huggingface.co/unsloth). Para elegir otro:
`duende instalar --modelo qwen3.5-9b`. Si no tienes sitio en C:, `duende instalar --carpeta D:\modelos`.

Para ver qué ha detectado sin bajar nada: `duende equipo`.

### Lo que medí yo (portátil con RTX 5060 de 8 GB y 32 GB de RAM)

| Modelo | Velocidad escribiendo |
|---|---|
| Qwen4 35B-A3B (128k de contexto) | 26-31 tokens/s |
| Qwen3.5 4B | ~65 tokens/s |

---

## ¿Sin gráfica? Modelos gratis de NVIDIA en la nube

Si tu ordenador no tiene gráfica (o es muy justo), Duende puede usar modelos enormes que corren en la nube de NVIDIA,
**gratis**, con una clave que te dan en su web. No se baja ningún modelo.

1. Entra en [build.nvidia.com](https://build.nvidia.com), crea una cuenta y genera una **API key**.
2. Guárdala en PowerShell (una sola vez):
   ```powershell
   setx NVIDIA_API_KEY "tu-clave"
   ```
3. Cierra la terminal, abre otra y escribe:
   ```
   duende --nvidia
   ```
   Sale un menú con flechas con los modelos disponibles (Kimi, GLM, Mistral Large, Nemotron…). El que elijas se
   recuerda para la próxima vez. Para ir directo: `duende --nvidia --modelo nvidia/nemotron-3-ultra-550b-a55b`.

Si quieres que `duende` a secas use siempre la nube: `duende instalar --nvidia`. Para volver a tu PC: `duende --local`.

Ten en cuenta:
- Lo que escribes y lo que Duende lee de tus archivos **sí sale de tu ordenador** (va a NVIDIA). Para cosas privadas,
  mejor un modelo local.
- El servicio gratis a veces está saturado: Duende espera y reintenta solo. Si un modelo va muy lento, prueba otro.
- No todos los modelos usan igual de bien las herramientas. Con Nemotron 3 Ultra y Kimi lo he probado y funcionan.
- La clave se lee de la variable `NVIDIA_API_KEY`: Duende no la guarda en ningún archivo.

---

## Cómo funciona por dentro

Duende tiene dos partes: **el cerebro** y **las manos**.

```
  tú ──► Duende (este programa) ──► llama.cpp + el modelo   ← el cerebro: decide qué hacer
              │
              └──► herramientas                              ← las manos: lo hacen de verdad
                   archivos · terminal · internet · navegador · ratón y teclado · memoria
```

1. Le escribes una petición.
2. El modelo piensa y, en vez de solo contestar, **pide usar una herramienta** («lee este archivo», «ejecuta este
   comando»…).
3. Duende la ejecuta en tu PC y le devuelve el resultado al modelo.
4. Se repite hasta que la tarea está hecha y comprobada.

**El cerebro** es [llama.cpp](https://github.com/ggml-org/llama.cpp). Duende lo arranca con `--fit`, que mira cuánta
memoria libre tiene **tu** gráfica y reparte el modelo: lo que cabe va a la gráfica y el resto, a la RAM. Por eso la
misma instalación vale para una gráfica de 6 GB, una de 24 GB o un PC sin gráfica.

**Las manos** son 23 herramientas:

| Grupo | Herramientas | Qué hacen |
|---|---|---|
| Archivos | `read_file` `write_file` `edit_file` `list_dir` `find_files` `grep` | Leer, crear, editar y buscar archivos (también PDF y Excel) |
| Terminal | `run_command` `process` `shell` | Ejecutar comandos (PowerShell, cmd, bash), dejar cosas en segundo plano y que le avise al acabar |
| Internet | `web_search` `web_fetch` | Buscar (DuckDuckGo) y leer páginas |
| Escritorio | `screenshot` `computer` `windows` `clipboard` `show_image` | Ver la pantalla, mover el ratón, escribir, manejar ventanas |
| Navegador | `browser` | Un Chrome propio para webs que necesitan JavaScript |
| Organización | `todo` `ask_user` `memory` `skill` `recall` `agent` | Lista de tareas, preguntarte, recordar cosas de ti, aprender «habilidades», buscar en conversaciones anteriores y repartir trabajo en subagentes |

Las peligrosas (borrar, apagar, tocar el registro, ejecutar como administrador) **te piden permiso** antes, salvo que
actives `/modo libre`.

---

## Comandos dentro de Duende

| Comando | Qué hace |
|---|---|
| `Esc` | Para lo que está haciendo |
| *escribir mientras trabaja* + `Enter` | Le pasas una nota que lee en el siguiente paso, sin pararlo |
| `/modo libre` | No pregunta nunca (`/modo normal` para volver) |
| `/pensar auto` | Piensa solo cuando hace falta (por defecto). También `siempre` o `nunca` |
| `/aprende [nombre]` | Guarda lo que acaba de hacer como habilidad, para hacerlo directo la próxima vez |
| `/habilidades` | Lo que ha aprendido (en `~\.duende\habilidades`, editable a mano) |
| `/deshacer` | Devuelve el último archivo que tocó a como estaba |
| `/conversaciones` · `/seguir N` | Ver y retomar conversaciones anteriores |
| `/modelo` | Cambiar a otro modelo que tengas bajado, sin perder la conversación |
| `/perfil ahorro` | Deja más gráfica libre (si juegas o editas vídeo a la vez) |
| `/memoria` | Abre lo que recuerda de ti |
| `Alt+V` | Pega una imagen del portapapeles (una captura de Win+Shift+S) |
| `!comando` | Ejecutas tú algo en la terminal, sin pasar por el modelo |
| `/info` | Modelo, velocidad y memoria de la gráfica |
| `/ayuda` o `?` | Todos los comandos y atajos |

Para una sola orden sin entrar: `duende "cuánto ocupa mi carpeta Descargas"`.

Si pones un archivo **`DUENDE.md`** en la carpeta de un proyecto, Duende lo lee al empezar (como unas instrucciones
para ese proyecto).

---

## Si algo falla

| Problema | Solución |
|---|---|
| `duende` no se encuentra | Cierra la terminal y abre otra nueva |
| «Aún no hay modelo» | Ejecuta `duende instalar` |
| No cabe en el disco | `duende instalar --carpeta D:\modelos` o un modelo más pequeño (`--modelo qwen3.5-4b`) |
| El modelo no arranca | Mira `%USERPROFILE%\.duende\logs\servidor.log`. Si es la gráfica, prueba `duende instalar --backend vulkan` |
| «VIGILANTE: la gráfica llegó a…» | Otro programa usa la gráfica. Ciérralo o usa `/perfil ahorro` |
| Va muy lento | Normal sin gráfica o con poca RAM. Prueba un modelo más pequeño |
| El navegador no abre | Instala Google Chrome, o ejecuta `uvx playwright install chromium` |
| La herramienta `bash` no va | Instala [Git para Windows](https://git-scm.com/download/win) (trae bash). PowerShell funciona sin nada más |

---

## Desinstalar

```powershell
uv tool uninstall duende
Remove-Item -Recurse "$env:USERPROFILE\.duende"   # ajustes, conversaciones, llama.cpp y los modelos
```

---

## Privacidad

- Con un modelo local, lo que escribes y tus archivos **no salen de tu ordenador**. (Con `--nvidia`, sí: van a la nube
  de NVIDIA.)
- Solo se conecta a internet si le pides buscar o abrir una web, y al instalar (para bajar llama.cpp de GitHub y el
  modelo de Hugging Face).
- Duende no manda estadísticas ni nada parecido a ningún sitio.
- Todo lo suyo vive en `%USERPROFILE%\.duende`: puedes mirarlo y borrarlo cuando quieras.

---

## Licencia

[MIT](LICENSE). La plantilla `duende/plantillas/qwen4.jinja` es la oficial de Qwen4 (Apache 2.0) con un pequeño
cambio. Los modelos tienen su propia licencia: mírala en su página de Hugging Face.
