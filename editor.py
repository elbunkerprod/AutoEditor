#!/usr/bin/env python3
"""
AutoEditor: graba pantalla + camara/capturadora y despues detecta clases y reels solo.

Comandos:
  python editor.py devices   -> lista camaras, capturadoras y microfonos
  python editor.py record    -> graba (pantalla + camara + mic) en bloques de N minutos
  python editor.py stop      -> frena la grabacion de forma limpia
  python editor.py process   -> transcribe (Whisper), elige clips (Ollama) y corta (ffmpeg)

Solo usa ffmpeg + faster-whisper + Ollama. Todo local y gratis.
"""
import argparse
import gc
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

BASE = Path(__file__).resolve().parent
CONFIG = BASE / "config.json"

DEFAULTS = {
    "output_dir": str(Path.home() / "Videos" / "AutoEditor"),
    "camera": "",            # nombre exacto de la camara o capturadora (ver: devices). Vacio = solo pantalla
    "camera_size": "",       # ej "1280x720". Vacio = que elija el dispositivo
    "audio": "",             # nombre exacto del microfono (ver: devices). Vacio = sin audio
    "fps": 30,
    "screen_width": 1920,    # la pantalla se escala a este ancho al grabar
    "camera_overlay_width": 480,
    "segment_minutes": 20,
    "quality_cq": 28,        # NVENC: menor = mejor calidad y mas peso (24-32 anda bien)
    "whisper_model": "small",
    "whisper_device": "cuda",  # poner "cpu" si da error de cuBLAS/cuDNN
    "language": "es",
    "ollama_model": "qwen2.5:7b",  # si se te queda corto de VRAM: qwen2.5:3b
    "ollama_url": "http://localhost:11434",
    "reel_min_s": 20,
    "reel_max_s": 60,
    "window_min": 10,
    "min_speech_ratio": 0.2,  # si en un bloque hablas menos que esto, se ignora
}


def load_config():
    if not CONFIG.exists():
        CONFIG.write_text(json.dumps(DEFAULTS, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"Cree {CONFIG}. Editalo (camara, audio) y volve a correr el comando.")
    cfg = dict(DEFAULTS)
    cfg.update(json.loads(CONFIG.read_text(encoding="utf-8")))
    return cfg


def need_ffmpeg():
    if not shutil.which("ffmpeg"):
        sys.exit("No encuentro ffmpeg. Instalalo con:  winget install Gyan.FFmpeg  (y reabri la terminal)")


def dirs(cfg):
    out = Path(cfg["output_dir"])
    d = {k: out / k for k in ("raw", "Clases", "Reels", "transcripts")}
    for p in d.values():
        p.mkdir(parents=True, exist_ok=True)
    d["out"] = out
    return d


def pid_alive(pid):
    try:
        r = subprocess.run(["tasklist", "/FI", f"PID eq {pid}"], capture_output=True, text=True)
        return str(pid) in r.stdout
    except Exception:
        return False


NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


# ---------------------------------------------------------------- devices
def cmd_devices(cfg):
    need_ffmpeg()
    r = subprocess.run(["ffmpeg", "-hide_banner", "-list_devices", "true", "-f", "dshow", "-i", "dummy"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    print(r.stderr)
    print('Copia el nombre EXACTO (lo que va entre comillas) a "camera" y "audio" en config.json')


# ---------------------------------------------------------------- record
def build_record_cmd(cfg, raw_dir):
    fps = int(cfg["fps"])
    seg = int(cfg["segment_minutes"]) * 60
    stamp = time.strftime("%Y-%m-%d_%H-%M-%S")
    a = ["ffmpeg", "-hide_banner", "-loglevel", "warning", "-y",
         "-use_wallclock_as_timestamps", "1",
         "-f", "gdigrab", "-framerate", str(fps), "-draw_mouse", "1", "-i", "desktop"]
    idx = 1
    cam_idx = aud_idx = None
    if cfg["camera"]:
        a += ["-use_wallclock_as_timestamps", "1", "-thread_queue_size", "512", "-rtbufsize", "256M",
              "-f", "dshow"]
        if cfg["camera_size"]:
            a += ["-video_size", cfg["camera_size"]]
        a += ["-framerate", str(fps), "-i", f"video={cfg['camera']}"]
        cam_idx = idx
        idx += 1
    if cfg["audio"]:
        a += ["-use_wallclock_as_timestamps", "1", "-thread_queue_size", "512",
              "-f", "dshow", "-i", f"audio={cfg['audio']}"]
        aud_idx = idx
        idx += 1

    sw = int(cfg["screen_width"])
    if cam_idx is not None:
        cw = int(cfg["camera_overlay_width"])
        fc = (f"[0:v]fps={fps},scale={sw}:-2,format=yuv420p[s];"
              f"[{cam_idx}:v]fps={fps},scale={cw}:-2,format=yuv420p[c];"
              f"[s][c]overlay=W-w-20:H-h-20[v]")
    else:
        fc = f"[0:v]fps={fps},scale={sw}:-2,format=yuv420p[v]"
    a += ["-filter_complex", fc, "-map", "[v]"]
    if aud_idx is not None:
        a += ["-map", f"{aud_idx}:a", "-c:a", "aac", "-b:a", "160k"]
    a += ["-c:v", "h264_nvenc", "-preset", "p4", "-rc", "vbr", "-cq", str(cfg["quality_cq"]),
          "-b:v", "0", "-g", str(fps * 2),
          "-force_key_frames", f"expr:gte(t,n_forced*{seg})",
          "-f", "segment", "-segment_time", str(seg), "-reset_timestamps", "1",
          "-segment_format", "matroska",
          str(raw_dir / f"rec_{stamp}_%03d.mkv")]
    return a


def cmd_record(cfg):
    need_ffmpeg()
    d = dirs(cfg)
    pidf, stopf = d["out"] / "recorder.pid", d["out"] / "STOP"
    if pidf.exists() and pid_alive(int(pidf.read_text() or 0)):
        sys.exit("Ya hay una grabacion corriendo. Usa: python editor.py stop")
    if stopf.exists():
        stopf.unlink()
    pidf.write_text(str(os.getpid()))
    if not cfg["camera"]:
        print("Aviso: 'camera' esta vacio, graba solo pantalla.")
    log = open(d["out"] / "recorder.log", "a", encoding="utf-8")
    try:
        while not stopf.exists():
            cmd = build_record_cmd(cfg, d["raw"])
            log.write(f"\n--- {time.ctime()} ---\n{' '.join(cmd)}\n")
            log.flush()
            p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=log, stdout=log,
                                 creationflags=NO_WINDOW)
            while p.poll() is None:
                if stopf.exists():
                    try:
                        p.stdin.write(b"q")
                        p.stdin.flush()
                    except Exception:
                        pass
                    try:
                        p.wait(timeout=30)
                    except subprocess.TimeoutExpired:
                        p.kill()
                    break
                time.sleep(1)
            if not stopf.exists():
                log.write("ffmpeg se corto solo, reintento en 10s (mira este log)\n")
                log.flush()
                time.sleep(10)
    finally:
        pidf.unlink(missing_ok=True)
        stopf.unlink(missing_ok=True)
        log.close()


def cmd_stop(cfg):
    d = dirs(cfg)
    (d["out"] / "STOP").write_text("stop")
    print("Listo, se frena en unos segundos.")


# ---------------------------------------------------------------- helpers
def srt_time(t):
    ms = int(round(max(t, 0) * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02}:{m:02}:{s:02},{ms:03}"


def make_srt(segs, start, end, path):
    out, n = [], 1
    for s in segs:
        if s["end"] <= start or s["start"] >= end:
            continue
        a, b = max(s["start"], start) - start, min(s["end"], end) - start
        words = s["text"].split()
        if not words:
            continue
        chunks = [words[i:i + 6] for i in range(0, len(words), 6)]
        dur = (b - a) / len(chunks)
        for i, c in enumerate(chunks):
            out.append(f"{n}\n{srt_time(a + i * dur)} --> {srt_time(a + (i + 1) * dur)}\n{' '.join(c)}\n")
            n += 1
    Path(path).write_text("\n".join(out), encoding="utf-8")


def safe_name(s):
    s = re.sub(r"[^\w\- ]", "", s, flags=re.UNICODE).strip()
    return (s or "sin titulo")[:60]


def mmss(t):
    return f"{int(t) // 60:02}:{int(t) % 60:02}"


# ---------------------------------------------------------------- whisper
def transcribe(cfg, f):
    from faster_whisper import WhisperModel
    attempts = [(cfg["whisper_device"], "int8_float16" if cfg["whisper_device"] == "cuda" else "int8")]
    if cfg["whisper_device"] != "cpu":
        attempts.append(("cpu", "int8"))
    last = None
    for device, ctype in attempts:
        try:
            model = WhisperModel(cfg["whisper_model"], device=device, compute_type=ctype)
            it, info = model.transcribe(str(f), language=cfg["language"], vad_filter=True,
                                        vad_parameters={"min_silence_duration_ms": 700})
            segs = [{"start": s.start, "end": s.end, "text": s.text.strip()} for s in it]
            del model
            gc.collect()
            return segs, info.duration
        except Exception as e:  # falta cuBLAS/cuDNN, poca VRAM, etc.
            last = e
            print(f"  Whisper fallo en {device}: {e}")
    raise RuntimeError(f"No pude transcribir: {last}")


# ---------------------------------------------------------------- ollama
def ollama(cfg, prompt, keep="5m"):
    body = json.dumps({"model": cfg["ollama_model"], "prompt": prompt, "stream": False,
                       "format": "json", "keep_alive": keep,
                       "options": {"temperature": 0.2, "num_ctx": 6144}}).encode()
    req = urllib.request.Request(cfg["ollama_url"] + "/api/generate", body,
                                 {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=600) as r:
        txt = json.loads(r.read())["response"]
    try:
        return json.loads(txt)
    except Exception:
        return {}


def check_ollama(cfg):
    try:
        urllib.request.urlopen(cfg["ollama_url"] + "/api/tags", timeout=5)
    except Exception:
        sys.exit("Ollama no esta corriendo. Abrilo y proba:  ollama pull " + cfg["ollama_model"])


def pick_reels(cfg, segs):
    mn, mx = int(cfg["reel_min_s"]), int(cfg["reel_max_s"])
    win = int(cfg["window_min"]) * 60
    groups = {}
    for s in segs:
        groups.setdefault(int(s["start"] // win), []).append(s)
    starts = [s["start"] for s in segs]
    ends = [s["end"] for s in segs]
    found = []
    for _, g in sorted(groups.items()):
        text = "\n".join(f"[{int(s['start'])}] {s['text']}" for s in g)
        prompt = (
            "Sos un editor de video de redes sociales. Abajo hay la transcripcion de una grabacion, "
            "con el segundo de inicio entre corchetes.\n"
            f"Elegi hasta 3 fragmentos que funcionen solos como reel de {mn} a {mx} segundos: "
            "una idea completa, con gancho al principio y cierre al final, que se entienda sin lo anterior. "
            "Si no hay nada bueno, no inventes.\n"
            'Responde SOLO JSON: {"clips":[{"start":<segundo>,"end":<segundo>,"title":"<titulo corto>"}]}\n\n'
            + text)
        res = ollama(cfg, prompt)
        for c in res.get("clips", []) if isinstance(res, dict) else []:
            try:
                s0 = min(starts, key=lambda x: abs(x - float(c["start"])))
                e0 = min(ends, key=lambda x: abs(x - float(c["end"])))
            except Exception:
                continue
            if mn * 0.7 <= e0 - s0 <= mx + 20:
                found.append((s0, e0, str(c.get("title", "reel"))))
    found.sort()
    clean, last_end = [], -1
    for s0, e0, t in found:  # sacar solapados
        if s0 >= last_end:
            clean.append((s0, e0, t))
            last_end = e0
    return clean


def class_title(cfg, segs):
    sample = " ".join(s["text"] for s in segs)[:2500]
    res = ollama(cfg, 'Dale un titulo corto (maximo 8 palabras) a esta clase o charla. '
                      'Responde SOLO JSON: {"title":"..."}\n\n' + sample)
    return safe_name(res.get("title", "")) if isinstance(res, dict) else "clase"


# ---------------------------------------------------------------- ffmpeg cortes
ENC = ["-c:v", "h264_nvenc", "-preset", "p5", "-cq", "23", "-b:v", "0",
       "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart"]


def cut_reel(src, start, end, segs, dst):
    dst = Path(dst)
    srt = dst.parent / "_sub.srt"
    make_srt(segs, start, end, srt)
    vf = ("split[a][b];"
          "[a]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,boxblur=25:5[bg];"
          "[b]scale=1080:-2[fg];"
          "[bg][fg]overlay=(W-w)/2:(H-h)/2,"
          "subtitles=_sub.srt:force_style='Alignment=2,FontSize=14,MarginV=260,Outline=2,Bold=1'")
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{start:.2f}", "-i", str(src),
           "-t", f"{end - start:.2f}", "-vf", vf] + ENC + [dst.name]
    r = subprocess.run(cmd, cwd=dst.parent, creationflags=NO_WINDOW)
    srt.unlink(missing_ok=True)
    return r.returncode == 0


def remux_class(src, dst):
    r = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(src),
                        "-c", "copy", "-movflags", "+faststart", str(dst)], creationflags=NO_WINDOW)
    return r.returncode == 0


# ---------------------------------------------------------------- process
def cmd_process(cfg, force=False):
    need_ffmpeg()
    d = dirs(cfg)
    pidf = d["out"] / "recorder.pid"
    if pidf.exists() and pid_alive(int(pidf.read_text() or 0)) and not force:
        sys.exit("Estas grabando. Procesar mientras grabas te come la PC. Frena con 'stop' o usa --force.")
    check_ollama(cfg)
    state_f = d["out"] / "processed.json"
    done = set(json.loads(state_f.read_text())) if state_f.exists() else set()
    index = d["out"] / "indice.md"

    todo = [f for f in sorted(d["raw"].glob("*.mkv"))
            if f.name not in done and time.time() - f.stat().st_mtime > 90]
    if not todo:
        print("No hay grabaciones nuevas para procesar.")
        return
    for f in todo:
        print(f"\n== {f.name}")
        tf = d["transcripts"] / (f.stem + ".json")
        if tf.exists():
            data = json.loads(tf.read_text(encoding="utf-8"))
            segs, dur = data["segs"], data["dur"]
        else:
            print("  transcribiendo...")
            segs, dur = transcribe(cfg, f)
            tf.write_text(json.dumps({"segs": segs, "dur": dur}, ensure_ascii=False), encoding="utf-8")
        speech = sum(s["end"] - s["start"] for s in segs)
        if dur <= 0 or speech / dur < cfg["min_speech_ratio"]:
            print("  casi no hablaste en este bloque, lo salteo.")
            done.add(f.name)
            state_f.write_text(json.dumps(sorted(done)))
            continue

        print("  buscando clips con Ollama...")
        title = class_title(cfg, segs)
        class_path = d["Clases"] / f"{f.stem}_{title}.mp4"
        ok = remux_class(f, class_path)
        lines = [f"\n## {f.name} — {title}\n", f"- Clase: `Clases/{class_path.name}`" if ok else "- Clase: fallo el remux"]
        reels = pick_reels(cfg, segs)
        for i, (s0, e0, t) in enumerate(reels, 1):
            dst = d["Reels"] / f"{f.stem}_r{i}_{safe_name(t)}.mp4"
            print(f"  reel {i}: {mmss(s0)}-{mmss(e0)} {t}")
            ok = cut_reel(f, s0, e0, segs, dst)
            lines.append(f"- Reel {i} ({mmss(s0)}-{mmss(e0)}): {t} -> `Reels/{dst.name}`" + ("" if ok else "  (fallo el corte)"))
        with open(index, "a", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
        done.add(f.name)
        state_f.write_text(json.dumps(sorted(done)))

    try:  # soltar la VRAM de Ollama
        ollama(cfg, "ok", keep="0")
    except Exception:
        pass
    print(f"\nListo. Mira {d['out']} (carpetas Clases, Reels e indice.md)")


def main():
    ap = argparse.ArgumentParser(description="AutoEditor")
    ap.add_argument("cmd", choices=["devices", "record", "stop", "process"])
    ap.add_argument("--force", action="store_true", help="procesar aunque se este grabando")
    a = ap.parse_args()
    cfg = load_config()
    {"devices": cmd_devices, "record": cmd_record, "stop": cmd_stop}.get(a.cmd, lambda c: None)(cfg) \
        if a.cmd != "process" else cmd_process(cfg, a.force)


if __name__ == "__main__":
    main()
