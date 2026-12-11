#!/usr/bin/env python3
"""
Editor de audio multipista para AutoEditor.

Toma una grabacion hecha por la app (video + pistas separadas en stems/) y
permite:

  - aplicar una cadena de VST3 al/los microfonos (pedalboard),
  - re-mezclar micro + loopback con el ducking,
  - escribir un .mkv nuevo con el video original y el audio procesado.

No toca la grabacion original: siempre escribe archivos nuevos.
"""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# carpeta estandar de VST3 en Windows (para abrir el selector ahi)
VST3_DIR = Path(r"C:\Program Files\Common Files\VST3")
if not VST3_DIR.is_dir():
    VST3_DIR = Path(os.environ.get("COMMONPROGRAMFILES", r"C:\Program Files")) / "VST3"


# ---------------------------------------------------------------- grabaciones
def recordings(output_dir):
    """Lista de grabaciones con pistas separadas, la mas nueva primero."""
    base = Path(output_dir)
    sdir = base / "stems"
    if not sdir.is_dir():
        return []
    out = []
    for man in sorted(sdir.glob("*_stems.json"), reverse=True):
        try:
            data = json.loads(man.read_text(encoding="utf-8"))
        except Exception:
            continue
        stamp = man.name[:-len("_stems.json")]
        video = base / "raw" / data.get("video", "")
        fuentes = data.get("fuentes", {})
        raw_cam = base / "raw" / fuentes.get("camara", "")
        raw_scr = base / "raw" / fuentes.get("pantalla", "")
        stems = []
        for s in data.get("stems", []):
            p = sdir / s.get("archivo", "")
            if p.exists():
                stems.append({**s, "ruta": p})
        if not stems:
            continue
        out.append({
            "stamp": stamp,
            "video": video if video.exists() else None,
            "raw_cam": raw_cam if raw_cam.exists() else None,
            "raw_scr": raw_scr if raw_scr.exists() else None,
            "stems": stems,
            "mics": [s for s in stems if s.get("tipo") == "mic"],
            "loop": next((s for s in stems if s.get("tipo") == "loop"), None),
        })
    return out


def label(rec):
    mics = ", ".join(m.get("dispositivo", "mic").split("(")[0].strip()
                     for m in rec["mics"])
    return f"{rec['stamp']}  ·  {mics or 'sin mic'}{' + loop' if rec['loop'] else ''}"


# ---------------------------------------------------------------- VST3
def plugin_name(path):
    p = Path(path)
    return p.stem


def validate_chain(paths):
    """Devuelve (ok, mensaje). No carga nada, solo chequea que existan."""
    for p in paths:
        if not Path(p).exists():
            return False, f"No encuentro el plugin: {p}"
    return True, ""


def _py():
    """Intérprete para los subprocesos (el mismo que corre la app)."""
    return sys.executable or "python"


def _run_worker(args, timeout=600):
    """Corre studio.py con un comando interno y devuelve (rc, salida)."""
    cmd = [_py(), str(Path(__file__).resolve())] + [str(a) for a in args]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout,
                           creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired:
        return 124, "El plugin tardó demasiado (se colgó)."
    txt = ((r.stdout or "") + (r.stderr or "")).strip()
    return r.returncode, txt


def check_plugin(path):
    """Prueba cargar un plugin en un subproceso (un plugin roto no tumba la app).

    Devuelve (ok, motivo).
    """
    if not Path(path).exists():
        return False, "no existe"
    rc, txt = _run_worker(["--check", path], timeout=90)
    if rc == 0:
        return True, ""
    if rc < 0 or rc >= 128 or rc == 124:
        return False, "el plugin cerró el proceso (incompatible o pide licencia)"
    low = txt.lower()
    if "instrument" in low:
        return False, "es un instrumento (no procesa audio de entrada)"
    if "unsupported" in low:
        return False, "el plugin no es compatible (probá la versión x64)"
    if "does not support" in low and "output" in low:
        return False, "no soporta salida estéreo"
    return False, (txt.splitlines()[-1] if txt else "no se pudo cargar")[:180]


def process_wav(src, dst, chain, sr_target=48000):
    """Aplica la cadena VST3 a un wav, en un subproceso. Devuelve el destino."""
    if not chain:
        return Path(src)
    rc, txt = _run_worker(["--process", src, dst] + list(chain))
    if rc != 0 or not Path(dst).exists():
        if rc < 0 or rc >= 128:
            raise RuntimeError(
                "Un plugin de la cadena cerró el proceso. Probá quitando el "
                "último plugin que agregaste a la lista.")
        raise RuntimeError(txt[-600:] or "falló el procesado de plugins")
    return Path(dst)


def _worker_check(path):
    """Carga el plugin y lo usa con audio de prueba (asi detecta los rotos)."""
    import numpy as np
    from pedalboard import Pedalboard, load_plugin
    plug = load_plugin(str(path))
    board = Pedalboard([plug])          # aca fallan los instrumentos
    if len(getattr(plug, "parameters", {}) or {}) == 0:
        pass                            # sin parametros: puede ser un efecto fijo
    sr = 48000
    t = np.linspace(0, 0.25, int(sr * 0.25), endpoint=False)
    sig = np.stack([0.1 * np.sin(2 * np.pi * 220 * t)] * 2).astype(np.float32)
    out = board(sig, sr, reset=True)     # aca crashean los inestables
    if out.ndim < 1 or out.shape[0] < 1:
        raise RuntimeError("no devolvió audio")
    return 0


def _worker_process(src, dst, chain):
    from pedalboard import Pedalboard, load_plugin
    from pedalboard.io import AudioFile
    board = Pedalboard([load_plugin(str(p)) for p in chain])
    with AudioFile(str(src)) as f:
        audio = f.read(f.frames)
        sr = f.samplerate
    out = board(audio, sr, reset=True)
    # algunos plugins devuelven mono: normalizamos a estéreo
    if out.ndim == 1:
        out = out[None, :]
    if out.shape[0] == 1:
        out = out.repeat(2, axis=0)
    elif out.shape[0] > 2:
        out = out[:2]
    with AudioFile(str(dst), "w", sr, out.shape[0]) as o:
        o.write(out)
    return 0


# ---------------------------------------------------------------- mezcla
def build_mix(mic_files, loop_file, dst, duck):
    """Mezcla micros + loopback con el mismo ducking que la grabacion."""
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y"]
    for f in mic_files:
        cmd += ["-i", str(f)]
    n_mic = len(mic_files)
    if loop_file:
        cmd += ["-i", str(loop_file)]
    g = []
    for i in range(n_mic):
        g.append(f"[{i}:a]aresample=48000,aformat=sample_fmts=fltp:"
                 f"channel_layouts=stereo[m{i}]")
    if n_mic > 1:
        g.append("".join(f"[m{i}]" for i in range(n_mic)) +
                 f"amix=inputs={n_mic}:normalize=0[micsum]")
    elif n_mic == 1:
        g.append("[m0]anull[micsum]")
    if loop_file is None:
        if n_mic:
            g.append("[micsum]anull[aout]")
        else:
            raise ValueError("no hay pistas para mezclar")
    else:
        li = n_mic
        g.append(f"[{li}:a]aresample=48000,aformat=sample_fmts=fltp:"
                 f"channel_layouts=stereo[loop]")
        if n_mic:
            if duck.get("use_ducking", True):
                g.append("[micsum]asplit=2[mixmic][sc]")
                g.append(
                    f"[loop][sc]sidechaincompress="
                    f"threshold={duck.get('duck_threshold', 0.03)}:"
                    f"ratio={duck.get('duck_ratio', 8)}:"
                    f"attack={duck.get('duck_attack', 15)}:"
                    f"release={duck.get('duck_release', 350)}[loopd]")
                g.append("[mixmic][loopd]amix=inputs=2:normalize=0[aout]")
            else:
                g.append("[micsum][loop]amix=inputs=2:normalize=0[aout]")
        else:
            g.append("[loop]anull[aout]")
    cmd += ["-filter_complex", ";".join(g), "-map", "[aout]",
            "-c:a", "pcm_s16le", "-ar", "48000", str(dst)]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", creationflags=NO_WINDOW)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or "").strip()[-800:] or "ffmpeg fallo")
    return Path(dst)


def mux(video, mix, dst):
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
           "-i", str(video), "-i", str(mix),
           "-map", "0:v", "-map", "1:a", "-c:v", "copy",
           "-c:a", "aac", "-b:a", "192k", "-shortest", str(dst)]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", creationflags=NO_WINDOW)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or "").strip()[-800:] or "ffmpeg fallo")
    return Path(dst)


def render(rec, chain, duck, video_source="compuesta", progress=None):
    """Procesa una grabacion completa. Devuelve la ruta del mkv nuevo.
    video_source: "compuesta" | "pantalla" | "camara"
    """
    def say(msg):
        if progress:
            progress(msg)

    if rec["video"]:
        out_dir = rec["video"].parent.parent
    else:
        out_dir = Path(rec["stems"][0]["ruta"]).parent.parent
    work = out_dir / "edit" / rec["stamp"]
    work.mkdir(parents=True, exist_ok=True)

    if chain:
        ok, err = validate_chain(chain)
        if not ok:
            raise RuntimeError(err)

    mics = []
    for i, s in enumerate(rec["mics"]):
        src = s["ruta"]
        if chain:
            say(f"Procesando mic {i + 1} con {len(chain)} plugin(s)…")
            dst = work / f"mic{i}_proc.wav"
            mics.append(process_wav(src, dst, chain))
        else:
            mics.append(src)

    if not mics and not rec["loop"]:
        raise RuntimeError("esta grabación no tiene audio")

    say("Mezclando…")
    mix = build_mix(mics, rec["loop"]["ruta"] if rec["loop"] else None,
                    work / "mix.wav", duck)

    # elegir video fuente
    if video_source == "camara":
        src_video = rec["raw_cam"]
        sufijo = "_camara.mkv"
    elif video_source == "pantalla":
        src_video = rec["raw_scr"]
        sufijo = "_pantalla.mkv"
    else:
        src_video = rec["video"]
        sufijo = "_editado.mkv"

    if src_video:
        say(f" Pegando el audio al video ({video_source})…")
        dst = out_dir / "edit" / f"{rec['stamp']}{sufijo}"
        mux(src_video, mix, dst)
    else:
        dst = work / "mix.wav"
    say(f"Listo: {dst}")
    return dst


# ---------------------------------------------------------------- CLI interno
def _main(argv):
    """Se usa desde _run_worker: cada plugin corre aislado en su proceso."""
    if not argv:
        return 2
    cmd, rest = argv[0], argv[1:]
    try:
        if cmd == "--check" and rest:
            return _worker_check(rest[0])
        if cmd == "--process" and len(rest) >= 2:
            return _worker_process(rest[0], rest[1], rest[2:])
    except Exception as e:
        print(f"{type(e).__name__}: {e}", file=sys.stderr)
        return 1
    return 2


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
