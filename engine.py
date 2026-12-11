#!/usr/bin/env python3
"""
Motor de captura para la app PySide6 (app.py).

Un SOLO proceso ffmpeg hace todo (preview + grabacion) para no abrir dos veces
los dispositivos dshow:

  - pantalla (gdigrab)  -> vista horizontal (clase)
  - camara (dshow)      -> recuadro dentro de la horizontal
  - mics (dshow x N)    -> mezcla, y sidechain para el ducking
  - loopback (dshow)    -> se le baja el volumen con el mic (sidechaincompress)
  - preview             -> dos vistas (horizontal + vertical) apiladas en un
                           frame rgb24 que sale por stdout para la GUI
  - grabacion           -> segmentos matroska con h264_nvenc + aac

No toca editor.py ni config.json: usa app_config.json.
"""
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent
CONFIG = BASE / "app_config.json"

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

DEFAULTS = {
    "output_dir": str(Path.home() / "Videos" / "AutoEditor"),
    "capture_mode": "screen",    # "screen" = pantalla completa | "window" = una app/ventana
    "window_title": "",          # titulo exacto de la ventana a capturar (modo window)
    "camera": "",               # nombre exacto del dispositivo de video (ver list_devices)
    "camera_size": "",          # ej "1280x720". Vacio = lo que elija el dispositivo
    "mics": [],                 # lista de nombres exactos de microfonos
    "loopback": "",             # nombre exacto del loopback (o "")
    "use_ducking": True,        # bajar el loopback con el mic (sidechain)
    "duck_threshold": 0.03,     # 0..1  (0.03 ~ -30 dBFS)
    "duck_ratio": 8,            # 1..20
    "duck_attack": 15,          # ms
    "duck_release": 350,        # ms
    "follow_mouse": False,      # la captura sigue al mouse (zoom de seguimiento)
    "follow_zoom": 0.6,         # ancho del zoom de seguimiento (0.2 = muy cerca)
    "fps": 30,
    "screen_width": 1920,
    "camera_overlay_width": 480,
    "segment_minutes": 20,
    "quality_cq": 23,
    "preview_fps": 15,
    "preview_h": 400,           # alto de cada preview en px (modo "rapida")
    "preview_quality": "alta",  # "alta" = la preview usa la señal de grabación
    "record_stems": False,      # (historico: las pistas separadas ahora son siempre)
    "record_raw_sources": True,  # graba pantalla y camara crudas, aparte
    "vst_chain": [],            # plugins VST3 para la cadena de voz (editor)
}


def load_config():
    cfg = dict(DEFAULTS)
    if CONFIG.exists():
        try:
            cfg.update(json.loads(CONFIG.read_text(encoding="utf-8")))
        except Exception:
            pass
    cfg["scene_h"] = _migrate_scene(cfg.get("scene_h"), "h", cfg)
    cfg["scene_v"] = _migrate_scene(cfg.get("scene_v"), "v", cfg)
    return cfg


def _migrate_scene(scene, which, cfg):
    """Escenas nuevas o migracion desde el formato viejo (cam_x/cam_y/cam_zoom)."""
    if scene:
        return [dict(L) for L in scene]
    if which == "h":
        return [dict(L) for L in SCENE_H]
    base = [dict(L) for L in SCENE_V]
    if cfg.get("cam_x") or cfg.get("cam_y") or cfg.get("cam_zoom"):
        for L in base:
            if L.get("src") == "cam":
                L["x"] = float(cfg.get("cam_x", 0.5))
                L["y"] = float(cfg.get("cam_y", 0.5))
                L["w"] = round(float(cfg.get("cam_zoom", 1.0)), 3)
    return base


def save_config(cfg):
    CONFIG.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")


def have_ffmpeg():
    return shutil.which("ffmpeg")


def list_windows():
    """Titulos de ventanas visibles (para capturar una app puntual)."""
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    out, seen = [], set()

    EnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(hwnd, _lp):
        if not user32.IsWindowVisible(hwnd):
            return True
        n = user32.GetWindowTextLengthW(hwnd)
        if n == 0:
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        t = buf.value.strip()
        if t and t not in seen and not t.startswith("AutoEditor"):
            seen.add(t)
            out.append(t)
        return True

    user32.EnumWindows(EnumProc(cb), 0)
    return out


def list_devices():
    """Devuelve (videos, audios) leyendo el enumerado de dshow."""
    r = subprocess.run(
        ["ffmpeg", "-hide_banner", "-list_devices", "true", "-f", "dshow", "-i", "dummy"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        creationflags=NO_WINDOW,
    )
    videos, audios = [], []
    for line in (r.stderr or "").splitlines():
        m = re.search(r'"([^"]+)"\s*\((video|audio)\)', line)
        if not m:
            continue
        (videos if m.group(2) == "video" else audios).append(m.group(1))
    return videos, audios


SCENE_H = [
    {"src": "screen", "x": 0.5, "y": 0.5, "w": 1.0},
    {"src": "cam", "x": 0.86, "y": 0.85, "w": 0.26},
]
SCENE_V = [
    {"src": "backdrop"},
    {"src": "cam", "x": 0.5, "y": 0.62, "w": 1.0},
]


def _even(n, mn=2):
    n = int(round(float(n)))
    n -= n % 2
    return max(mn, n)


def preview_dims(cfg):
    """(ancho_h, ancho_vertical, ancho_cam, alto, ancho_total).

    Los tiles del preview salen de la MISMA señal que se graba (la pantalla
    normalizada a 16:9), así que lo que se ve en la preview es exactamente
    lo que sale en el archivo, solo que reescalado por la GUI.
    """
    ph = _even(cfg["preview_h"], 120)
    wH = _even(ph * 16 / 9)
    wV = _even(ph * 9 / 16)
    wC = min(_even(ph * 0.9), 480) if cfg.get("camera") else 0
    return wH, wV, wC, ph, wH + wV + wC


def preview_dims_hq(cfg):
    """Como preview_dims pero con el alto de la resolucion de grabacion.

    Se usa para generar los tiles de preview a la maxima calidad posible:
    el tile sale de la señal de grabacion (1920x1080) y la GUI lo reescala.
    """
    sw = _even(cfg["screen_width"], 320)
    sh = _even(sw * 9 / 16)
    wH = sw
    wV = _even(sh * 9 / 16)
    wC = min(_even(sh * 0.9), 640) if cfg.get("camera") else 0
    return wH, wV, wC, sh, wH + wV + wC


def preview_dims_hq_scaled(cfg, target_h=720):
    """Tiles HQ pero limitados a un alto razonable.

    Se mantiene la fuente a full 1920x1080 (para no perder detalle) pero el
    tile que viaja por el pipe es del tamaño que la GUI necesita mostrar,
    asi no movemos 100+ MB/s por la pipe.
    """
    sw = _even(cfg["screen_width"], 320)
    sh = _even(sw * 9 / 16)
    ph = _even(target_h, 240)
    # el tile H es el que se muestra grande: le damos todo el ancho disponible
    wH = _even(ph * 16 / 9)
    wV = _even(ph * 9 / 16)
    wC = min(_even(ph * 0.9), 640) if cfg.get("camera") else 0
    return wH, wV, wC, ph, wH + wV + wC


def cam_tile_h(cfg):
    wH, wV, wC, ph, _t = preview_dims(cfg)
    return _even(wC * 9 / 16) if wC else 0


def layer_rect(layer, fw, fh, aspect=16 / 9):
    """Rect (x, y, w, h) en px del frame destino para una capa de escena.

    'w' es el ancho de la capa como fracción del ancho del lienzo; la altura
    sale del aspect del lienzo (16:9 horizontal, 9:16 vertical) para que la
    cámara no se deforme.
    """
    w = max(2.0, float(layer.get("w", 1.0)) * fw)
    h = w / aspect if aspect else fh
    cx = float(layer.get("x", 0.5)) * fw
    cy = float(layer.get("y", 0.5)) * fh
    return cx - w / 2.0, cy - h / 2.0, w, h


def layer_rect_px(layer, fw, fh, aspect=16 / 9):
    """Igual que layer_rect pero devuelve el rect ya recortado al lienzo.

    Si la capa es más grande que el lienzo, se recorta (no se deforma ni
    desborda). Sirve para dibujar en el preview.
    """
    x, y, w, h = layer_rect(layer, fw, fh, aspect)
    if w <= fw and h <= fh:
        return x, y, w, h
    # recortar manteniendo el centro
    nw = min(w, fw)
    nh = min(h, fh)
    # si recortamos en un eje, mantenemos el aspect
    if w > fw:
        nh = nw / aspect
    if h > fh:
        nw = nh * aspect
    return x + (w - nw) / 2.0, y + (h - nh) / 2.0, nw, nh


def scene_aspect(which):
    """Aspect del lienzo de la escena: 16:9 horizontal, 9:16 vertical."""
    return 9 / 16 if which == "v" else 16 / 9


def clamp_layer(layer, fw, fh, aspect=16 / 9, margin=0.0):
    """Ajusta x/y/w para que la capa nunca se salga del lienzo.

    margin = fracción del lienzo que se permite quedar fuera (0 = siempre
    dentro del lienzo). Si la capa es más grande que el lienzo, se la centra.
    Devuelve True si modificó algo.
    """
    changed = False
    w = float(layer.get("w", 1.0))
    nw = max(0.05, min(w, 3.0))
    if abs(nw - w) > 1e-6:
        changed = True
    px = nw * fw
    py = (px / aspect) if aspect else fh

    # centro actual en px
    cx = float(layer.get("x", 0.5)) * fw
    cy = float(layer.get("y", 0.5)) * fh
    hx, hy = px / 2.0, py / 2.0

    # rango permitido del centro para que la capa no se salga
    lo_x = hx - fw * margin
    hi_x = fw - hx + fw * margin
    lo_y = hy - fh * margin
    hi_y = fh - hy + fh * margin

    if px >= fw:
        ncx = fw / 2.0            # más ancha que el lienzo: centrada
    else:
        ncx = min(max(cx, lo_x), hi_x)
    if py >= fh:
        ncy = fh / 2.0
    else:
        ncy = min(max(cy, lo_y), hi_y)

    nxf = round(ncx / fw, 4)
    nyf = round(ncy / fh, 4)
    if abs(nxf - float(layer.get("x", 0.5))) > 1e-4:
        changed = True
    if abs(nyf - float(layer.get("y", 0.5))) > 1e-4:
        changed = True
    layer["w"] = round(nw, 4)
    layer["x"] = nxf
    layer["y"] = nyf
    return changed


def clamp_scene(cfg, which):
    """Aplica clamp_layer a todas las capas de una escena. Devuelve si cambió."""
    key = "scene_h" if which == "h" else "scene_v"
    layers = cfg.get(key)
    if not layers:
        return False
    wH, wV, _wC, ph, _t = preview_dims(cfg)
    fw, fh = (wH, ph) if which == "h" else (wV, ph)
    aspect = scene_aspect(which)
    changed = False
    for L in layers:
        if L.get("src") == "backdrop":
            continue
        # la pantalla es 16:9 siempre; la cámara usa el aspect del lienzo
        a = 16 / 9 if L.get("src") == "screen" else aspect
        if clamp_layer(L, fw, fh, a):
            changed = True
    return changed


def _clamp_scene_in(cfg, which):
    """clamp_scene pero sobre el dict de config (modifica en el lugar)."""
    key = "scene_h" if which == "h" else "scene_v"
    layers = cfg.get(key)
    if not layers:
        return
    wH, wV, _wC, ph, _t = preview_dims(cfg)
    fw, fh = (wH, ph) if which == "h" else (wV, ph)
    aspect = scene_aspect(which)
    for L in layers:
        if L.get("src") == "backdrop":
            continue
        a = 16 / 9 if L.get("src") == "screen" else aspect
        clamp_layer(L, fw, fh, a)


def short_dev(name, n=22):
    """Nombre corto de un dispositivo, para mostrar en la GUI."""
    s = name.split("(")[0].strip() or name
    if len(s) > n:
        s = s[:n - 1] + "…"
    return s


def meter_dir(out_dir):
    """Carpeta donde ffmpeg escribe los niveles (una linea por bloque)."""
    d = Path(out_dir) / "meters"
    d.mkdir(parents=True, exist_ok=True)
    return d


def meter_specs(cfg):
    """[(key, etiqueta, archivo)] de cada medidor que va a escribir ffmpeg."""
    specs = []
    for i, m in enumerate(cfg.get("mics") or []):
        specs.append((f"mic{i}", short_dev(m), f"mic{i}.txt"))
    if cfg.get("loopback"):
        specs.append(("loop", "Loopback", "loop.txt"))
    specs.append(("master", "Mezcla", "master.txt"))
    return specs


def _meter_graph(g, src_label, out_label, path):
    """Deriva un tap de nivel desde src_label (no lo consume)."""
    safe = str(path).replace("\\", "/").replace(":", "\\:")
    g.append(f"[{src_label}]asplit=2[{out_label}][{out_label}m]")
    g.append(
        f"[{out_label}m]astats=metadata=1:reset=1,"
        f"ametadata=mode=print:key=lavfi.astats.Overall.RMS_level:"
        f"file='{safe}':direct=1,anullsink")


def scene_layers(cfg, which):
    """Copia de la escena 'h' o 'v' (con defaults si falta)."""
    key = "scene_h" if which == "h" else "scene_v"
    layers = cfg.get(key) or (SCENE_H if which == "h" else SCENE_V)
    return [dict(L) for L in layers]


def _scene_graph(g, scene, fps, sw, sh, scr_pool, cam_pool, tag, aspect=16 / 9):
    """Dibuja las capas de una escena sobre un lienzo negro. Devuelve el label.

    La pantalla siempre conserva su 16:9 (se recorta en lienzos verticales);
    la cámara usa el aspect del lienzo.
    """
    g.append(f"color=c=black:s={sw}x{sh}:r={fps},format=yuv420p,setsar=1[{tag}base]")
    cur = f"{tag}base"
    i = 0
    for L in scene:
        src = None
        lay_aspect = aspect
        if L.get("src") == "screen" and scr_pool:
            src = scr_pool.pop(0)
            lay_aspect = 16 / 9
        elif L.get("src") == "cam" and cam_pool:
            src = cam_pool.pop(0)
        if not src:
            continue
        x, y, w, h = layer_rect_px(L, sw, sh, lay_aspect)
        # la fuente se escala al tamaño pedido SIN deformarla: si el destino
        # no es del mismo aspect, se recorta (crop) en vez de estirar
        src_ar = 16 / 9 if L.get("src") == "screen" else lay_aspect
        dst_ar = w / h if h else src_ar
        ew, eh = _even(w), _even(h)
        if abs(src_ar - dst_ar) > 0.01:
            if src_ar > dst_ar:
                cw = int(round(eh * src_ar))
                cw = min(cw, ew)
                g.append(f"[{src}]scale={cw}:{eh},crop={ew}:{eh},setsar=1[{tag}s{i}]")
            else:
                chh = int(round(ew / src_ar))
                chh = min(chh, eh)
                g.append(f"[{src}]scale={ew}:{chh},crop={ew}:{eh},setsar=1[{tag}s{i}]")
        else:
            g.append(f"[{src}]scale={ew}:{eh},setsar=1[{tag}s{i}]")
        g.append(f"[{cur}][{tag}s{i}]overlay=x={int(round(x))}:y={int(round(y))}"
                 f":eval=init[{tag}o{i}]")
        cur = f"{tag}o{i}"
        i += 1
    if i == 0:
        g.append(f"[{tag}base]null[{tag}o0]")
        cur = f"{tag}o0"
    return cur


def build_cmd(cfg, recording, out_dir, duration=None, preview_target="pipe:1",
              preview_h=None):
    """Arma el comando ffmpeg. Devuelve (cmd, has_audio, (wH, wV, wC, ph, tileW))."""
    fps = int(cfg["fps"])
    seg = int(cfg["segment_minutes"]) * 60
    pv_fps = int(cfg["preview_fps"])
    sw = _even(cfg["screen_width"], 320)
    sh = _even(sw * 9 / 16)
    # los tiles de preview salen de la señal de grabacion: lo que se ve es
    # exactamente lo que se graba (la GUI solo lo reescala)
    if cfg.get("preview_quality", "alta") == "alta":
        wH, wV, wC, ph, tileW = preview_dims_hq_scaled(
            cfg, preview_h or cfg.get("preview_h", 400))
    else:
        wH, wV, wC, ph, tileW = preview_dims(cfg)
    stamp = time.strftime("%Y-%m-%d_%H-%M-%S")

    cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-use_wallclock_as_timestamps", "1",
        "-f", "gdigrab", "-framerate", str(fps), "-draw_mouse", "1",
        "-i", (f"title={cfg['window_title']}"
               if cfg.get("capture_mode") == "window" and cfg.get("window_title")
               else "desktop"),
    ]

    idx = 1
    cam_idx = None

    if cfg["camera"]:
        cmd += ["-use_wallclock_as_timestamps", "1", "-thread_queue_size", "512",
                "-rtbufsize", "256M", "-f", "dshow"]
        if cfg["camera_size"]:
            cmd += ["-video_size", cfg["camera_size"]]
        cmd += ["-framerate", str(fps), "-i", f"video={cfg['camera']}"]
        cam_idx = idx
        idx += 1

    mic_idx, loop_idx = [], None
    # Abrimos el audio tambien en la preview: asi los medidores muestran nivel
    # antes de grabar (y el ducking se puede chequear en vivo).
    if cfg["mics"]:
        for mic in cfg["mics"]:
            cmd += ["-use_wallclock_as_timestamps", "1", "-thread_queue_size", "512",
                    "-f", "dshow", "-i", f"audio={mic}"]
            mic_idx.append(idx)
            idx += 1
    if cfg["loopback"]:
        cmd += ["-use_wallclock_as_timestamps", "1", "-thread_queue_size", "512",
                "-f", "dshow", "-i", f"audio={cfg['loopback']}"]
        loop_idx = idx
        idx += 1

    has_audio = bool(mic_idx or loop_idx)

    # ---------------- video graph ----------------
    has_cam = cam_idx is not None
    # normalizar las capas: nunca deben quedar fuera del lienzo
    for _which in ("h", "v"):
        _clamp_scene_in(cfg, _which)
    scene_h = scene_layers(cfg, "h")
    n_scr_rec = sum(1 for L in scene_h if L.get("src") == "screen") if recording else 0
    n_cam_rec = sum(1 for L in scene_h if L.get("src") == "cam") if recording else 0
    # fuentes crudas: un archivo aparte por fuente, sin componer
    raw_src = bool(recording and cfg.get("record_raw_sources", True))
    n_scr_raw = 1 if raw_src else 0
    n_cam_raw = 1 if (raw_src and cam_idx is not None) else 0

    g = []
    # pantalla normalizada a 16:9 (letterbox si el monitor no es 16:9)
    g.append(f"[0:v]fps={fps},scale={sw}:{sh}:force_original_aspect_ratio=decrease,"
             f"pad={sw}:{sh}:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p[scr]")

    ns = 2 + n_scr_rec + n_scr_raw   # 2 tiles de preview + capas + crudo
    g.append(f"[scr]split={ns}" + "".join(f"[s{i}]" for i in range(ns)))
    scr_pool = [f"s{i}" for i in range(ns)]
    scr_raw = scr_pool[2 + n_scr_rec] if n_scr_raw else None

    cam_pool = []
    cam_raw = None
    if has_cam:
        nc = 1 + n_cam_rec + n_cam_raw
        g.append(f"[{cam_idx}:v]fps={fps},setsar=1[camsrc]")
        if nc > 1:
            g.append(f"[camsrc]split={nc}" + "".join(f"[cam{i}]" for i in range(nc)))
            cam_pool = [f"cam{i}" for i in range(nc)]
        else:
            cam_pool = ["camsrc"]
        if n_cam_raw:
            cam_raw = cam_pool[1 + n_cam_rec]

    # las fuentes crudas se escalan a 720p para que libx264 (CPU) las
    # codifique en tiempo real sin saturar la memoria ni chocar con NVENC
    if scr_raw:
        g.append(f"[{scr_raw}]scale=-2:720[scr_raw720]")
        scr_raw = "scr_raw720"
    if cam_raw:
        g.append(f"[{cam_raw}]scale=-2:720[cam_raw720]")
        cam_raw = "cam_raw720"

    # --- tiles de preview: pantalla, fondo vertical difuminado, camara ---
    g.append(f"[{scr_pool[0]}]fps={pv_fps},scale={wH}:{ph},setsar=1,format=rgb24[pH]")
    g.append(f"[{scr_pool[1]}]fps={pv_fps},scale={wV}:{ph}:force_original_aspect_ratio=increase,"
             f"crop={wV}:{ph},boxblur=6:3,setsar=1,format=rgb24[pB]")
    if has_cam:
        wCh = _even(wC * 9 / 16)
        g.append(f"[{cam_pool[0]}]fps={pv_fps},scale={wC}:{wCh},setsar=1,"
                 f"pad={wC}:{ph}:0:{(ph - wCh) // 2}:color=black,format=rgb24[pC]")
        g.append("[pH][pB][pC]hstack=inputs=3[vprev]")
    else:
        g.append("[pH][pB]hstack=inputs=2[vprev]")

    # --- grabacion: la escena horizontal tal cual ---
    if recording:
        vrec_label = _scene_graph(g, scene_h, fps, sw, sh, scr_pool[2:],
                                  cam_pool[1:], tag="r", aspect=sw / sh)

    # ---------------- audio graph ----------------
    if has_audio:
        mdir = meter_dir(out_dir)
        mic_labels = []
        for j, i in enumerate(mic_idx):
            g.append(f"[{i}:a]aresample=48000:async=1,"
                     f"aformat=sample_fmts=fltp:channel_layouts=stereo[am{i}]")
            _meter_graph(g, f"am{i}", f"amu{i}", mdir / f"mic{j}.txt")
            mic_labels.append(f"[amu{i}]")
        loop_label = None
        if loop_idx is not None:
            g.append(f"[{loop_idx}:a]aresample=48000:async=1,"
                     f"aformat=sample_fmts=fltp:channel_layouts=stereo[aloop]")
            _meter_graph(g, "aloop", "aloopu", mdir / "loop.txt")
            loop_label = "[aloopu]"

        if len(mic_labels) > 1:
            g.append("".join(mic_labels) + f"amix=inputs={len(mic_labels)}:normalize=0[micsum]")
        elif len(mic_labels) == 1:
            g.append(f"{mic_labels[0]}anull[micsum]")
        else:
            g.append(f"{loop_label}anull[aout]")  # solo loopback
            loop_label = None  # ya consumido

        if loop_label is not None and mic_labels:
            if cfg["use_ducking"]:
                g.append("[micsum]asplit=2[mixmic][sc]")
                g.append(
                    f"{loop_label}[sc]sidechaincompress="
                    f"threshold={cfg['duck_threshold']}:ratio={cfg['duck_ratio']}:"
                    f"attack={cfg['duck_attack']}:release={cfg['duck_release']}[loopd]"
                )
                g.append("[mixmic][loopd]amix=inputs=2:normalize=0[aout]")
            else:
                g.append(f"[micsum]{loop_label}amix=inputs=2:normalize=0[aout]")
        elif loop_label is None and mic_labels:
            g.append("[micsum]anull[aout]")

        # medidor de la mezcla final (ya con ducking)
        _meter_graph(g, "aout", "aoutu", mdir / "master.txt")

    cmd += ["-filter_complex", ";".join(g)]

    # ---------------- outputs ----------------
    if recording:
        raw = Path(out_dir) / "raw"
        raw.mkdir(parents=True, exist_ok=True)
        stem_meta = {"video": f"rec_{stamp}_000.mkv", "fuentes": {}, "stems": []}

        def _enc_v(codec="nvenc", extra=()):
            """Parametros de video para cada salida.
            nvenc = NVENC (solo la compuesta, 1 sesion). cpu = libx264 ultrafast
            (fuentes crudas; no chocan con NVENC que en RTX 2060 permite 1-2 sesiones)."""
            if codec == "nvenc":
                return ["-c:v", "h264_nvenc", "-preset", "p4", "-rc", "vbr",
                        "-cq", str(cfg["quality_cq"]), "-b:v", "0",
                        "-g", str(fps * 2),
                        "-force_key_frames", f"expr:gte(t,n_forced*{seg})"] + list(extra)
            return ["-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency",
                    "-crf", "22", "-g", str(fps * 2)] + list(extra)

        # --- 1) la escena compuesta (lista para subir) ---
        rec = ["-map", f"[{vrec_label}]"]
        if has_audio:
            rec += ["-map", "[aoutu]"]
        if duration:
            rec += ["-t", str(duration)]
        rec += _enc_v()
        if has_audio:
            rec += ["-c:a", "aac", "-b:a", "192k"]
        rec += ["-f", "segment", "-segment_time", str(seg), "-reset_timestamps", "1",
                "-segment_format", "matroska",
                str(raw / f"rec_{stamp}_%03d.mkv")]
        cmd += rec

        # --- 2) fuentes crudas, un archivo por fuente (para reencuadrar despues) ---
        st = ["-t", str(duration)] if duration else []
        if scr_raw:
            name = f"src_{stamp}_pantalla.mkv"
            cmd += ["-map", f"[{scr_raw}]"] + st + _enc_v("cpu",
                ["-f", "matroska", str(raw / name)])
            stem_meta["fuentes"]["pantalla"] = name
        if cam_raw:
            name = f"src_{stamp}_camara.mkv"
            cmd += ["-map", f"[{cam_raw}]"] + st + _enc_v("cpu",
                ["-f", "matroska", str(raw / name)])
            stem_meta["fuentes"]["camara"] = name

        # --- 3) pistas de audio separadas ---
        sdir = Path(out_dir) / "stems"
        sdir.mkdir(parents=True, exist_ok=True)
        stems = stem_meta["stems"]
        for j, i in enumerate(mic_idx):
            name = f"{stamp}_mic{j}.wav"
            cmd += ["-map", f"{i}:a"] + st + ["-c:a", "pcm_s16le", "-ar", "48000",
                                             str(sdir / name)]
            stems.append({"tipo": "mic", "archivo": name,
                          "dispositivo": cfg["mics"][j]})
        if loop_idx is not None:
            name = f"{stamp}_loop.wav"
            cmd += ["-map", f"{loop_idx}:a"] + st + [
                "-c:a", "pcm_s16le", "-ar", "48000", str(sdir / name)]
            stems.append({"tipo": "loop", "archivo": name,
                          "dispositivo": cfg["loopback"]})
        (sdir / f"{stamp}_stems.json").write_text(
            json.dumps(stem_meta, indent=2, ensure_ascii=False), encoding="utf-8")

    # en preview el audio solo alimenta los medidores: lo descartamos
    if not recording and has_audio:
        cmd += ["-map", "[aoutu]"]
        if duration:
            cmd += ["-t", str(duration)]
        cmd += ["-f", "null", "NUL"]

    prev = ["-map", "[vprev]"]
    if duration:
        prev += ["-t", str(duration)]
    prev += ["-f", "rawvideo", "-pix_fmt", "rgb24", "-r", str(pv_fps), preview_target]
    cmd += prev

    return cmd, has_audio, (wH, wV, wC, ph, tileW)


def _selftest():
    """Corre el grafo real 4s sin GUI y verifica que ffmpeg no tire error."""
    if not have_ffmpeg():
        print("No encuentro ffmpeg en PATH")
        return 1
    cfg = load_config()
    videos, audios = list_devices()
    print("videos:", videos)
    print("audios:", audios)

    loop = next((a for a in audios if "loopback" in a.lower()), "")
    mics = [a for a in audios if a != loop][:1]
    cfg["camera"] = ""          # sin camara en el test
    cfg["mics"] = mics
    cfg["loopback"] = loop
    cfg["use_ducking"] = True

    tmp = Path(Path.home() / "Videos" / "AutoEditor" / "_selftest")
    tmp.mkdir(parents=True, exist_ok=True)
    raw = tmp / "preview.raw"
    cmd, has_audio, dims = build_cmd(cfg, True, tmp, duration=4, preview_target=str(raw))

    print("\nCMD:\n" + " ".join(cmd) + "\n")
    print("has_audio:", has_audio, "dims(wH,wV,wC,ph,tileW):", dims)
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    print("returncode:", p.returncode)
    if p.stderr.strip():
        print("stderr:", p.stderr.strip()[-2000:])
    segs = list((tmp / "raw").glob("*.mkv"))
    print("segmentos:", [s.name for s in segs])
    print("preview.raw bytes:", raw.stat().st_size if raw.exists() else "NO EXISTE",
          "| esperado por frame:", dims[4] * dims[3] * 3)
    return 0 if p.returncode == 0 else 2


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "selftest":
        raise SystemExit(_selftest())
    print("Uso: python engine.py selftest")
