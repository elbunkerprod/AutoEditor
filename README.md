# AutoEditor

Graba pantalla + cámara/capturadora + micrófono apenas prendés la PC, y de noche te deja listas las clases y los reels. Todo local y gratis (ffmpeg + Whisper + Ollama). Pensado para Windows con tu RTX 2060.

## Instalación (una sola vez)

1. **Python 3.10+** (python.org, tildá "Add to PATH").
2. **ffmpeg**: en una terminal `winget install Gyan.FFmpeg` y reabrila.
3. **Ollama**: ollama.com, instalalo y después `ollama pull qwen2.5:7b`
   (si se te queda corto de VRAM: `ollama pull qwen2.5:3b` y cambialo en `config.json`).
4. **Librerías**: `pip install faster-whisper`
   Para que Whisper use la placa de video también hacen falta cuBLAS y cuDNN: `pip install nvidia-cublas-cu12 nvidia-cudnn-cu12`.
   Si te tira error de alguna DLL, poné `"whisper_device": "cpu"` en `config.json` y funciona igual, más lento.

## Configuración

1. `python editor.py devices` → te lista cámaras, capturadoras y micrófonos.
2. Se crea `config.json` la primera vez. Copiá los nombres EXACTOS a `"camera"` y `"audio"`.
   Si tu capturadora es picky, probá con `"camera_size": "1280x720"`.

## Uso

- `python editor.py record` graba en bloques de 20 min a la carpeta `Videos\AutoEditor\raw`.
- `python editor.py stop` frena limpio.
- `python editor.py process` transcribe, busca clips y corta. Deja:
  - `Clases/` cada bloque con título
  - `Reels/` clips verticales 1080x1920 con subtítulos
  - `indice.md` qué salió de cada grabación

**Probalo primero con 2 minutos de grabación** (esperá ~90 seg después del stop para que cuente como terminado).

### Que arranque solo al prender la PC

`Win + R` → `shell:startup` → creá un acceso directo con destino:
`pythonw C:\ruta\a\editor.py record`

### Que procese solo de noche

Programador de tareas de Windows → tarea nueva a las 4 AM → acción: `python C:\ruta\a\editor.py process`.
Si seguís grabando a esa hora no procesa (para no ahogar la máquina).

## Ojo

- Graba **toda** la pantalla: contraseñas, home banking, chats. Pará con `stop` cuando haga falta.
- Una hora de grabación pesa varios GB. Poné `output_dir` en un disco con espacio.
- Los clips los elige un modelo chico: a veces va a errarle. Revisá antes de publicar.
- Hoy no saca los silencios dentro de las clases (las deja enteras). Los reels sí salen sin relleno porque son tramos cortos de habla.
