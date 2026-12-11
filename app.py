#!/usr/bin/env python3
"""
AutoEditor GUI (PySide6)

Un solo proceso ffmpeg (ver engine.py) hace preview + grabacion.
- Elegir camara, varios microfonos y loopback.
- Previews en vivo: horizontal (clase) y vertical (reel).
- Ducking sidechain del loopback con el mic (para que no se repita la voz).

Correr:  D:\\ComfyUI\\WanVideoStudio\\.venv312\\Scripts\\python.exe app.py
o doble click en run_app.bat
"""
import re
import subprocess
import sys
import time
from pathlib import Path

from PySide6.QtCore import (
    QEasingCurve, QEvent, QPoint, QPointF, QPropertyAnimation, QRect, QRectF, QSize,
    Qt, QThread, QTimer, Signal,
)
from PySide6.QtGui import (
    QColor, QCursor, QFont, QImage, QLinearGradient, QPainter, QPen, QPixmap,
)
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout, QFrame,
    QGridLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMainWindow, QMessageBox, QPlainTextEdit, QPushButton,
    QSizePolicy, QSpinBox, QVBoxLayout, QWidget,
)

import engine
import studio

NO_CAM = "(sin cámara)"
NO_LOOP = "(ninguno)"

FL_ORANGE = "#ff8c1a"


def _even_local(n, mn=2):
    n = int(round(float(n)))
    n -= n % 2
    return max(mn, n)

STYLE = """
QMainWindow { background:#0c0d10; }
QDialog { background:#0c0d10; }
QWidget#central {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                stop:0 #14161b, stop:1 #0b0c0f);
}
QWidget { background:transparent; color:#d6d9de; font-size:12px; }

QFrame#card { background: rgba(255,255,255,0.035);
              border:1px solid rgba(255,255,255,0.065); border-radius:14px; }
QFrame#prev { background:#000;
              border:1px solid rgba(255,255,255,0.08); border-radius:12px; }

QLabel#sect { color:#7f858e; font-size:10px; font-weight:bold; letter-spacing:1.2px; }
QLabel#hint { color:#666c74; font-size:10px; }
QLabel#status { color:#9aa0a8; }
QLabel#rec { color:#ff5a48; font-weight:bold; font-size:13px; }

QPushButton { background: rgba(255,255,255,0.05);
              border:1px solid rgba(255,255,255,0.075); border-radius:9px;
              padding:6px 14px; color:#d6d9de; min-height:20px; }
QPushButton:hover { background: rgba(255,255,255,0.10);
                    border-color: rgba(255,140,26,0.55); }
QPushButton:pressed { background: rgba(255,255,255,0.03); }
QPushButton:disabled { color:#54595f; background: rgba(255,255,255,0.02);
                       border-color: rgba(255,255,255,0.035); }
QPushButton#rec { background: rgba(255,70,50,0.16);
                  border:1px solid rgba(255,90,70,0.45); color:#ff8d7c; font-weight:bold; }
QPushButton#rec:hover { background: rgba(255,70,50,0.26); }
QPushButton#rec:disabled { background: rgba(255,255,255,0.02); color:#54595f;
                           border-color: rgba(255,255,255,0.035); }
QPushButton#mini { padding:3px 10px; font-size:11px; border-radius:7px;
                   background: rgba(255,255,255,0.04); min-height:16px; }
QPushButton#mini:hover { background: rgba(255,255,255,0.11); }

QComboBox, QLineEdit, QSpinBox, QListWidget {
    background: rgba(0,0,0,0.34);
    border:1px solid rgba(255,255,255,0.07); border-radius:9px;
    padding:4px 7px; selection-background-color:#c96f10; color:#d6d9de; }
QComboBox:hover, QLineEdit:hover, QSpinBox:hover { border-color: rgba(255,255,255,0.15); }
QComboBox:focus, QLineEdit:focus, QSpinBox:focus { border-color: rgba(255,140,26,0.55); }
QComboBox::drop-down { border:0; width:18px; }
QComboBox QAbstractItemView {
    background:#15171b; border:1px solid rgba(255,255,255,0.09);
    selection-background-color:#c96f10; outline:0; }
QListWidget::item { padding:3px 5px; border-radius:6px; }
QListWidget::item:selected { background: rgba(255,140,26,0.16); }

QCheckBox { spacing:7px; color:#c0c5cb; background:transparent; }
QCheckBox::indicator { width:14px; height:14px; border-radius:4px;
                       border:1px solid rgba(255,255,255,0.16);
                       background: rgba(0,0,0,0.35); }
QCheckBox::indicator:checked { background:#e07b12; border-color:#ff8c1a; }

QPlainTextEdit {
    background: rgba(0,0,0,0.40);
    border:1px solid rgba(255,255,255,0.07); border-radius:10px;
    padding:6px 8px; color:#b9bec6; font-size:11px;
    selection-background-color:#c96f10; }

QScrollBar:vertical { background:transparent; width:8px; margin:2px; }
QScrollBar::handle:vertical { background: rgba(255,255,255,0.14); border-radius:4px; }
QScrollBar::add-line, QScrollBar::sub-line { height:0; }

QToolTip { background:#1b1d22; color:#dfe2e7;
           border:1px solid rgba(255,255,255,0.12); padding:5px 7px; }
"""


class MeterBar(QWidget):
    """Medidor de nivel horizontal con pico, estilo mixer (FL)."""

    def __init__(self, label, parent=None):
        super().__init__(parent)
        self.label = label
        self.db = -90.0
        self.peak = -90.0
        self._hold = 0
        self.setMinimumHeight(30)
        self.setMinimumWidth(140)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_db(self, db):
        db = -90.0 if db is None else max(-90.0, min(6.0, float(db)))
        self.db = db
        if db > self.peak:
            self.peak = db
            self._hold = 30
        else:
            self._hold -= 1
            if self._hold <= 0:
                self.peak += (db - self.peak) * 0.10
        self.update()

    def _frac(self, db):
        return max(0.0, min(1.0, (db + 60.0) / 60.0))

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        r = self.rect()
        f = QFont()
        f.setPointSize(7)
        p.setFont(f)
        p.setPen(QColor("#7c828a"))
        p.drawText(QRect(0, 1, r.width(), 12), Qt.AlignLeft | Qt.AlignVCenter,
                   self.label.upper())
        top = 15
        bar = QRectF(0, top, max(10, r.width() - 40), max(6, r.height() - top - 4))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, 16))
        p.drawRoundedRect(bar, 3, 3)

        fr = self._frac(self.db)
        if fr > 0.002:
            g = QLinearGradient(bar.left(), 0, bar.right(), 0)
            g.setColorAt(0.0, QColor("#2ec46b"))
            g.setColorAt(0.62, QColor("#c9d23a"))
            g.setColorAt(0.84, QColor("#e2a326"))
            g.setColorAt(1.0, QColor("#e6492d"))
            p.save()
            p.setClipRect(QRectF(bar.left(), bar.top(), bar.width() * fr, bar.height()))
            p.setBrush(g)
            p.drawRoundedRect(bar, 3, 3)
            p.restore()

        px = bar.left() + bar.width() * self._frac(self.peak)
        p.setPen(QPen(QColor(240, 243, 247, 190), 1.2))
        p.drawLine(QPointF(px, bar.top() + 1), QPointF(px, bar.bottom() - 1))

        p.setPen(QColor("#8f959d"))
        p.setFont(f)
        txt = "—" if self.db <= -89 else f"{self.db:4.0f}"
        p.drawText(QRect(r.width() - 38, top - 2, 38, r.height() - top),
                   Qt.AlignRight | Qt.AlignVCenter, txt)
        p.end()



class FlFader(QWidget):
    """Fader vertical estilo mixer de FL Studio (dibujado vectorial, nítido)."""

    valueChanged = Signal(float)

    def __init__(self, label, mn, mx, value, decimals=0, suffix="", default=None, parent=None):
        super().__init__(parent)
        self._label = label
        self._mn = float(mn)
        self._mx = float(mx)
        self._dec = int(decimals)
        self._suffix = suffix
        self._default = float(default if default is not None else value)
        self._val = float(value)
        self._dragging = False
        self.setMinimumSize(58, 190)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setCursor(Qt.PointingHandCursor)
        self._hover = False
        self.setToolTip("Arrastrá vertical · rueda para ajustar · doble click = reset")

    def enterEvent(self, _e):
        self._hover = True
        self.update()

    def leaveEvent(self, _e):
        self._hover = False
        self.update()

    # ---- geometria ----
    def _track(self):
        h = self.height()
        top = 10
        bottom = h - 40
        return top, bottom, max(20, bottom - top)

    def _value_to_y(self, val):
        _top, bottom, th = self._track()
        t = 0.0 if self._mx == self._mn else (val - self._mn) / (self._mx - self._mn)
        t = min(max(t, 0.0), 1.0)
        return bottom - t * th

    def _y_to_value(self, y):
        _top, bottom, th = self._track()
        t = (bottom - y) / th if th else 0.0
        t = min(max(t, 0.0), 1.0)
        return self._mn + t * (self._mx - self._mn)

    def value(self):
        return round(self._val, self._dec) if self._dec else int(round(self._val))

    def setValue(self, v):
        v = min(max(float(v), self._mn), self._mx)
        v = float(int(round(v))) if self._dec == 0 else round(v, self._dec)
        if v != self._val:
            self._val = v
            self.valueChanged.emit(self.value())
            self.update()

    # ---- mouse ----
    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._dragging = True
            # click en cualquier punto del fader: salta a esa posición (estilo FL)
            self.setValue(self._y_to_value(e.position().y()))
            e.accept()

    def mouseMoveEvent(self, e):
        if self._dragging:
            self.setValue(self._y_to_value(e.position().y()))
            e.accept()

    def mouseReleaseEvent(self, e):
        if self._dragging:
            self._dragging = False
            e.accept()

    def mouseDoubleClickEvent(self, e):
        self.setValue(self._default)
        e.accept()

    def wheelEvent(self, e):
        step = (self._mx - self._mn) / 100.0
        if self._dec == 0:
            step = max(1.0, round(step))
        self.setValue(self._val + (step if e.angleDelta().y() > 0 else -step))
        e.accept()

    def sizeHint(self):
        return QSize(60, 200)

    # ---- dibujo ----
    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        w, h = self.width(), self.height()
        top, bottom, th = self._track()
        cx = w / 2.0
        en = self.isEnabled()

        slot_w = 12
        slot = QRectF(cx - slot_w / 2, top, slot_w, th)
        g = QLinearGradient(slot.left(), 0, slot.right(), 0)
        g.setColorAt(0.0, QColor("#050506"))
        g.setColorAt(0.5, QColor("#17171a"))
        g.setColorAt(1.0, QColor("#050506"))
        p.setPen(Qt.NoPen)
        p.setBrush(g)
        p.drawRoundedRect(slot, 5, 5)
        p.setPen(QPen(QColor("#000000"), 1))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(slot, 5, 5)

        p.setPen(QPen(QColor("#3b3b41"), 1))
        n = 10
        for i in range(n + 1):
            y = top + th * i / n
            p.drawLine(int(cx - slot_w / 2 - 6), int(y), int(cx - slot_w / 2 - 3), int(y))
            p.drawLine(int(cx + slot_w / 2 + 3), int(y), int(cx + slot_w / 2 + 6), int(y))

        y = self._value_to_y(self._val)
        hw = min(w - 10, slot_w + 30)
        hh = 22
        cap = QRectF(cx - hw / 2, y - hh / 2, hw, hh)
        cg = QLinearGradient(0, cap.top(), 0, cap.bottom())
        if en:
            cg.setColorAt(0.00, QColor("#ffffff" if self._hover else "#f6f6f6"))
            cg.setColorAt(0.45, QColor("#e2e2e2" if self._hover else "#d0d0d0"))
            cg.setColorAt(0.55, QColor("#c6c6c6" if self._hover else "#b6b6b6"))
            cg.setColorAt(1.00, QColor("#9a9a9a" if self._hover else "#8c8c8c"))
        else:
            cg.setColorAt(0.0, QColor("#6a6a6a"))
            cg.setColorAt(1.0, QColor("#464646"))
        p.setBrush(cg)
        p.setPen(QPen(QColor("#141414"), 1))
        p.drawRoundedRect(cap, 4, 4)

        p.setPen(QPen(QColor(FL_ORANGE) if en else QColor("#7a5a2a"), 2))
        p.drawLine(int(cap.left() + 4), int(y), int(cap.right() - 4), int(y))

        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#8a8a8a") if en else QColor("#555555"))
        p.drawEllipse(QRectF(cap.left() + 4, cap.top() + 4, 3, 3))
        p.drawEllipse(QRectF(cap.right() - 7, cap.top() + 4, 3, 3))

        val_txt = (f"{self.value()}{self._suffix}" if self._dec == 0
                   else f"{self._val:.{self._dec}f}{self._suffix}")
        p.setPen(QColor(FL_ORANGE) if en else QColor("#7a5a2a"))
        f = QFont(); f.setPointSize(9); f.setBold(True)
        p.setFont(f)
        p.drawText(QRectF(0, h - 34, w, 16), Qt.AlignHCenter | Qt.AlignVCenter, val_txt)
        p.setPen(QColor("#c9c9c9") if en else QColor("#6a6a6a"))
        f2 = QFont(); f2.setPointSize(8)
        p.setFont(f2)
        p.drawText(QRectF(0, h - 18, w, 14), Qt.AlignHCenter | Qt.AlignVCenter, self._label)


class OverlayWindow(QWidget):
    """Ventana flotante chiquita, siempre arriba, click-through, excluida de la captura."""

    def __init__(self):
        super().__init__(None)
        self.setWindowFlags(
            Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
            | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setFixedSize(296, 168)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(5)
        row = QHBoxLayout()
        row.setSpacing(6)
        self.dot = QLabel("●")
        self.dot.setStyleSheet("color:#ff3b30;font-size:13px;")
        self.info = QLabel("REC")
        self.info.setStyleSheet("color:#f0f0f0;font-size:12px;font-weight:bold;")
        self.tag = QLabel("")
        self.tag.setStyleSheet("color:#ff8c1a;font-size:10px;")
        row.addWidget(self.dot)
        row.addWidget(self.info)
        row.addStretch(1)
        row.addWidget(self.tag)
        lay.addLayout(row)

        thumbs = QHBoxLayout()
        thumbs.setSpacing(6)
        self.thumb_h = QLabel()
        self.thumb_h.setAlignment(Qt.AlignCenter)
        self.thumb_h.setStyleSheet("background:transparent;border:1px solid #3a3a3f;")
        self.thumb_v = QLabel()
        self.thumb_v.setAlignment(Qt.AlignCenter)
        self.thumb_v.setStyleSheet("background:transparent;border:1px solid #ff8c1a;")
        thumbs.addWidget(self.thumb_h, 1)
        thumbs.addWidget(self.thumb_v, 0)
        lay.addLayout(thumbs, 1)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        avail_w = self.width() - 20 - 6
        avail_h = self.height() - 48
        h = int(min(avail_h, avail_w / (16 / 9 + 9 / 16)))
        h -= h % 2
        if h < 20:
            return
        self.thumb_h.setFixedSize(int(h * 16 / 9), h)
        self.thumb_v.setFixedSize(int(h * 9 / 16), h)

    def set_frames(self, img_h, img_v):
        if img_h is not None:
            self.thumb_h.setPixmap(QPixmap.fromImage(img_h).scaled(
                self.thumb_h.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))
        if img_v is not None:
            self.thumb_v.setPixmap(QPixmap.fromImage(img_v).scaled(
                self.thumb_v.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def set_rec(self, on, text="", tag=""):
        self.dot.setStyleSheet(
            "color:#ff3b30;font-size:13px;" if on else "color:#8a8a8a;font-size:13px;")
        self.info.setText(text)
        self.tag.setText(tag)

    def home_pos(self):
        scr = QApplication.primaryScreen().availableGeometry()
        return QPoint(scr.right() - self.width() - 22, scr.bottom() - self.height() - 22)

    def place_bottom_right(self):
        self.move(self.home_pos())

    def hidden_pos(self):
        scr = QApplication.primaryScreen().availableGeometry()
        return QPoint(scr.right() + 8, self.y())

    def exclude_from_capture(self):
        try:
            import ctypes
            ctypes.windll.user32.SetWindowDisplayAffinity(int(self.winId()), 0x11)  # WDA_EXCLUDEFROMCAPTURE
        except Exception:
            pass

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setBrush(QColor(18, 18, 20, 190))
        p.setPen(QPen(QColor(255, 140, 26, 210), 1))
        p.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 12, 12)


class DeviceLoader(QThread):
    done = Signal(list, list)

    def run(self):
        try:
            videos, audios = engine.list_devices()
        except Exception:
            videos, audios = [], []
        self.done.emit(videos, audios)


class PreviewReader(QThread):
    got = Signal(QImage)

    def __init__(self, proc, frame_bytes, tile_w, ph):
        super().__init__()
        self.proc = proc
        self.frame_bytes = frame_bytes
        self.tile_w = tile_w
        self.ph = ph
        self._stop = False

    def run(self):
        buf = bytearray(self.frame_bytes)
        view = memoryview(buf)
        while not self._stop:
            n = 0
            while n < self.frame_bytes:
                chunk = self.proc.stdout.read(self.frame_bytes - n)
                if not chunk:
                    return
                view[n:n + len(chunk)] = chunk
                n += len(chunk)
            img = QImage(bytes(buf), self.tile_w, self.ph,
                         self.tile_w * 3, QImage.Format_RGB888).copy()
            self.got.emit(img)

    def stop(self):
        self._stop = True


class RenderWorker(QThread):
    """Corre la mezcla/el VST3 fuera del hilo de la UI."""
    msg = Signal(str)
    done = Signal(bool, str)

    def __init__(self, rec, chain, duck, video_source="compuesta"):
        super().__init__()
        self.rec = rec
        self.chain = list(chain)
        self.duck = dict(duck)
        self.video_source = video_source

    def run(self):
        try:
            dst = studio.render(self.rec, self.chain, self.duck,
                                video_source=self.video_source,
                                progress=self.msg.emit)
            self.done.emit(True, str(dst))
        except Exception as e:
            self.done.emit(False, str(e))


class EditorDialog(QDialog):
    """Elegir una grabación, aplicarle VST3 al mic y reencodear el audio."""

    def __init__(self, parent, cfg):
        super().__init__(parent)
        self.cfg = cfg
        self.worker = None
        self.setWindowTitle("Editor de audio — VST3")
        self.resize(760, 620)
        self.setStyleSheet(STYLE)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)

        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(self._sect("Grabación"))
        self.cmb_rec = QComboBox()
        top.addWidget(self.cmb_rec, 1)
        b_ref = QPushButton("↻")
        b_ref.setObjectName("mini")
        b_ref.setFixedWidth(30)
        b_ref.clicked.connect(self.reload)
        top.addWidget(b_ref)
        lay.addLayout(top)

        lay.addWidget(self._sect("Cadena de plugins (en orden)"))
        self.lst = QListWidget()
        self.lst.setMinimumHeight(150)
        lay.addWidget(self.lst, 1)

        row = QHBoxLayout()
        row.setSpacing(6)
        for text, tip, fn in (
                ("+ Agregar VST3", "Elegir un plugin .vst3", self.add_plugin),
                ("✕", "Quitar el seleccionado", self.remove_plugin),
                ("↑", "Mover arriba", lambda: self.move_plugin(-1)),
                ("↓", "Mover abajo", lambda: self.move_plugin(1)),
                ("Limpiar", "Vaciar la cadena", self.clear_plugins)):
            b = QPushButton(text)
            b.setObjectName("mini")
            b.setToolTip(tip)
            b.clicked.connect(fn)
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)

        self.chk_bypass = QCheckBox("No aplicar plugins (solo remezclar con ducking)")
        lay.addWidget(self.chk_bypass)

        # selector de fuente de video
        vs_row = QHBoxLayout()
        vs_row.setSpacing(8)
        vs_row.addWidget(self._sect("Video fuente"))
        self.cmb_vsrc = QComboBox()
        self.cmb_vsrc.addItem("Compuesta (lista para subir)", "compuesta")
        self.cmb_vsrc.addItem("Pantalla cruda (reencuadrar)", "pantalla")
        self.cmb_vsrc.addItem("Cámara cruda (reencuadrar)", "camara")
        self.cmb_vsrc.setToolTip(
            "Compuesta = escena con capas. Pantalla/Cámara = grabadas aparte, "
            "sin composición, para reencuadrar después.")
        vs_row.addWidget(self.cmb_vsrc, 1)
        lay.addLayout(vs_row)

        go = QHBoxLayout()
        self.btn_render = QPushButton("Procesar y guardar .mkv")
        self.btn_render.setObjectName("rec")
        self.btn_render.clicked.connect(self.render)
        self.btn_close = QPushButton("Cerrar")
        self.btn_close.clicked.connect(self.reject)
        go.addWidget(self.btn_render)
        go.addStretch(1)
        go.addWidget(self.btn_close)
        lay.addLayout(go)

        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMinimumHeight(90)
        lay.addWidget(self.log)

        self.reload()

    def _sect(self, t):
        l = QLabel(t.upper())
        l.setObjectName("sect")
        return l

    # -------------------------------------------------- grabaciones
    def reload(self):
        self.recs = studio.recordings(self.cfg["output_dir"])
        self.cmb_rec.clear()
        for r in self.recs:
            self.cmb_rec.addItem(studio.label(r))
        if not self.recs:
            self.cmb_rec.addItem("(todavía no hay grabaciones con pistas)")
            self.btn_render.setEnabled(False)
        else:
            self.btn_render.setEnabled(True)
        self.load_chain()

    # -------------------------------------------------- cadena
    def load_chain(self):
        self.lst.clear()
        for p in self.cfg.get("vst_chain", []):
            self.lst.addItem(studio.plugin_name(p))
            self.lst.item(self.lst.count() - 1).setToolTip(p)

    def save_chain(self):
        self.cfg["vst_chain"] = self.chain()
        engine.save_config(self.cfg)

    def chain(self):
        return [self.lst.item(i).toolTip() for i in range(self.lst.count())]

    def add_plugin(self):
        files, _ = QFileDialog.getOpenFileNames(
            self, "Elegir plugin VST3", str(studio.VST3_DIR),
            "Plugins VST3 (*.vst3);;Todos (*)")
        if not files:
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        malos = []
        try:
            for f in files:
                ok, why = studio.check_plugin(f)
                if not ok:
                    malos.append(f"{Path(f).name}: {why}")
                    continue
                self.lst.addItem(studio.plugin_name(f))
                self.lst.item(self.lst.count() - 1).setToolTip(f)
        finally:
            QApplication.restoreOverrideCursor()
        self.save_chain()
        if malos:
            QMessageBox.warning(self, "Plugin no usable",
                                "No pude cargar:\n\n" + "\n".join(malos))

    def remove_plugin(self):
        r = self.lst.currentRow()
        if r >= 0:
            self.lst.takeItem(r)
            self.save_chain()

    def move_plugin(self, d):
        r = self.lst.currentRow()
        n = r + d
        if r < 0 or n < 0 or n >= self.lst.count():
            return
        it = self.lst.takeItem(r)
        self.lst.insertItem(n, it)
        self.lst.setCurrentRow(n)
        self.save_chain()

    def clear_plugins(self):
        self.lst.clear()
        self.save_chain()

    # -------------------------------------------------- render
    def render(self):
        i = self.cmb_rec.currentIndex()
        if i < 0 or i >= len(self.recs):
            return
        chain = [] if self.chk_bypass.isChecked() else self.chain()
        ok, err = studio.validate_chain(chain)
        if not ok:
            QMessageBox.warning(self, "Plugin no encontrado", err)
            return
        vsrc = self.cmb_vsrc.currentData()
        rec = self.recs[i]
        # si no existe la fuente elegida, avisa
        if vsrc == "camara" and not rec.get("raw_cam"):
            QMessageBox.warning(self, "Sin cámara cruda",
                                "Esta grabación no tiene cámara grabada por separado.")
            return
        if vsrc == "pantalla" and not rec.get("raw_scr"):
            QMessageBox.warning(self, "Sin pantalla cruda",
                                "Esta grabación no tiene pantalla grabada por separado.")
            return
        self.btn_render.setEnabled(False)
        self.log.appendPlainText("— Procesando —")
        self.worker = RenderWorker(rec, chain, self.cfg, vsrc)
        self.worker.msg.connect(self.log.appendPlainText)
        self.worker.done.connect(self._done)
        self.worker.start()

    def _done(self, ok, text):
        self.btn_render.setEnabled(True)
        self.log.appendPlainText(("✔ " if ok else "✘ ") + text)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("AutoEditor — Grabador de clases y reels")
        self.cfg = engine.load_config()
        self.proc = None
        self.reader = None
        self.logf = None
        self.dims = engine.preview_dims(self.cfg)
        if self.cfg.get("preview_quality", "alta") == "alta":
            self.dims = engine.preview_dims_hq_scaled(self.cfg, 720)
        self.state = "idle"
        self.elapsed = 0
        self.rec_on = False
        self._auto_preview_pending = True
        self._t_h = self._t_b = self._t_c = None
        self._img_h = self._img_v = None
        self._rects_h, self._rects_v = [], []
        self._drag = None
        self._follow_pos = (0.5, 0.5)
        self._ov_slide = False
        self._ov_anim = None
        self._mouse_log = None
        self._starting = False
        self.setStyleSheet(STYLE)
        self._build_ui()
        self.overlay = OverlayWindow()
        self._save_debounce = QTimer(self)
        self._save_debounce.setSingleShot(True)
        self._save_debounce.timeout.connect(lambda: engine.save_config(self.cfg))
        self._ov_back = QTimer(self)
        self._ov_back.setSingleShot(True)
        self._ov_back.timeout.connect(self._overlay_back)
        self._ov_watch = QTimer(self)
        self._ov_watch.timeout.connect(self._overlay_watch)
        self._ov_watch.start(110)
        self._load_cfg_into_ui()
        self._setup_meters(self.cfg)
        self.refresh_devices()

    # ---------------------------------------------------------------- UI
    def _build_ui(self):
        central = QWidget()
        central.setObjectName("central")
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        # ------------------------------------------------ entradas
        top = QHBoxLayout()
        top.setSpacing(10)
        root.addLayout(top)

        card_in, cin = self._card("Entradas")
        grid = QGridLayout()
        grid.setHorizontalSpacing(9)
        grid.setVerticalSpacing(7)
        grid.setColumnStretch(1, 3)
        grid.setColumnStretch(3, 2)
        cin.addLayout(grid)

        self.cmb_cam = QComboBox()
        self.cmb_loop = QComboBox()
        self.cmb_src = QComboBox()
        self.btn_wrefresh = QPushButton("↻")
        self.btn_wrefresh.setObjectName("mini")
        self.btn_wrefresh.setFixedWidth(28)
        self.btn_wrefresh.setToolTip("Refrescar la lista de ventanas")
        self.btn_wrefresh.clicked.connect(self.reload_windows)
        rowsrc = QHBoxLayout()
        rowsrc.setSpacing(6)
        rowsrc.addWidget(self.cmb_src, 1)
        rowsrc.addWidget(self.btn_wrefresh)

        self.lst_mics = QListWidget()
        self.lst_mics.setMinimumWidth(240)
        self.lst_mics.setMaximumHeight(84)
        self.lst_mics.setToolTip("Tildá uno o varios micrófonos")

        self.ed_out = QLineEdit()
        btn_dir = QPushButton("…")
        btn_dir.setObjectName("mini")
        btn_dir.setFixedWidth(30)
        btn_dir.clicked.connect(self.pick_dir)
        rowdir = QHBoxLayout()
        rowdir.setSpacing(6)
        rowdir.addWidget(self.ed_out, 1)
        rowdir.addWidget(btn_dir)

        grid.addWidget(self._hint("Capturar"), 0, 0)
        grid.addLayout(rowsrc, 0, 1)
        grid.addWidget(self._hint("Cámara"), 0, 2)
        grid.addWidget(self.cmb_cam, 0, 3)
        grid.addWidget(self._hint("Micros"), 1, 0, Qt.AlignTop)
        grid.addWidget(self.lst_mics, 1, 1, 1, 3)
        grid.addWidget(self._hint("Loopback"), 2, 0)
        grid.addWidget(self.cmb_loop, 2, 1)
        grid.addWidget(self._hint("Carpeta"), 2, 2)
        grid.addLayout(rowdir, 2, 3)
        top.addWidget(card_in, 1)

        col = QVBoxLayout()
        col.setSpacing(6)
        self.btn_adv = QPushButton("Ajustes finos")
        self.btn_adv.setCheckable(True)
        self.btn_adv.setToolTip("Ducking, calidad y seguimiento del mouse")
        self.btn_adv.toggled.connect(self._toggle_adv)
        self.btn_refresh = QPushButton("↻  Dispositivos")
        self.btn_refresh.setObjectName("mini")
        self.btn_refresh.clicked.connect(self.refresh_devices)
        col.addWidget(self.btn_adv)
        col.addWidget(self.btn_refresh)
        col.addStretch(1)
        top.addLayout(col)

        # ------------------------------------------------ ajustes finos
        self.panel_adv = QFrame()
        self.panel_adv.setObjectName("card")
        self.panel_adv.setVisible(False)
        av = QHBoxLayout(self.panel_adv)
        av.setContentsMargins(16, 10, 16, 12)
        av.setSpacing(18)

        dux = QVBoxLayout()
        dux.setSpacing(3)
        dux.addWidget(self._sect("Ducking del loopback"))
        self.chk_duck = QCheckBox("Bajar el loopback con el mic (sidechain)")
        dux.addWidget(self.chk_duck)
        dux.addWidget(self._hint(
            "Arrastrá ↕ · rueda del mouse · doble click = volver al valor original"))
        frow = QHBoxLayout()
        frow.setSpacing(10)
        self.f_thr = FlFader("Umbral", 0.005, 0.5, self.cfg["duck_threshold"], decimals=3)
        self.f_ratio = FlFader("Ratio", 1, 20, self.cfg["duck_ratio"])
        self.f_att = FlFader("Ataque", 1, 500, self.cfg["duck_attack"], suffix=" ms")
        self.f_rel = FlFader("Release", 20, 2000, self.cfg["duck_release"], suffix=" ms")
        for f in (self.f_thr, self.f_ratio, self.f_att, self.f_rel):
            frow.addWidget(f)
            f.valueChanged.connect(self._on_duck_changed)
        dux.addLayout(frow, 1)
        av.addLayout(dux, 4)

        gx = QVBoxLayout()
        gx.setSpacing(3)
        gx.addWidget(self._sect("Grabación"))
        aform = QFormLayout()
        aform.setHorizontalSpacing(9)
        aform.setVerticalSpacing(6)
        self.sp_seg = QSpinBox()
        self.sp_seg.setRange(1, 120)
        self.sp_seg.setSuffix(" min")
        self.sp_cq = QSpinBox()
        self.sp_cq.setRange(14, 34)
        self.sp_cq.setToolTip(
            "Calidad del video. 14-18 = casi sin pérdida (archivo grande), "
            "20-24 = recomendado, 28+ = comprimido (se ve borroso el texto)")
        self.chk_stems = QCheckBox("Pistas separadas (siempre activas)")
        self.chk_stems.setChecked(True)
        self.chk_stems.setEnabled(False)
        self.chk_stems.setToolTip(
            "Cada grabación guarda mic y loopback por separado en stems/,\n"
            "para poder re-mezclar o aplicar VST3 después sin perder calidad.")
        self.chk_overlay = QCheckBox("Ventana flotante de estado")
        self.chk_overlay.setChecked(True)
        self.cmb_pvq = QComboBox()
        self.cmb_pvq.addItem("Alta (igual que la grabación)", "alta")
        self.cmb_pvq.addItem("Rápida (más liviana)", "rapida")
        self.cmb_pvq.setToolTip(
            "Alta: la preview usa la misma señal 1920x1080 que se graba.\n"
            "Rápida: tiles más chicos, menos CPU.")
        aform.addRow("Bloques de:", self.sp_seg)
        aform.addRow("Calidad:", self.sp_cq)
        aform.addRow("Preview:", self.cmb_pvq)
        aform.addRow(self.chk_stems)
        aform.addRow(self.chk_overlay)
        gx.addLayout(aform)
        av.addLayout(gx, 3)

        mx = QVBoxLayout()
        mx.setSpacing(6)
        mx.addWidget(self._sect("Mouse"))
        self.chk_follow = QCheckBox("Seguir el mouse")
        self.chk_follow.setToolTip(
            "Acerca la pantalla y la mueve con el cursor (se ve en las dos vistas previas)")
        self.chk_follow.toggled.connect(self.on_follow_toggled)
        self.sp_follow = QSpinBox()
        self.sp_follow.setRange(20, 100)
        self.sp_follow.setSuffix(" %")
        self.sp_follow.setToolTip("Qué tanto se acerca la pantalla al seguir el mouse")
        self.sp_follow.setValue(int(float(self.cfg.get("follow_zoom", 0.6)) * 100))
        self.sp_follow.valueChanged.connect(self._on_follow_zoom)
        mx.addWidget(self.chk_follow)
        mx.addWidget(self.sp_follow)
        mx.addStretch(1)
        av.addLayout(mx, 2)
        root.addWidget(self.panel_adv)

        # ------------------------------------------------ previews
        prev = QHBoxLayout()
        prev.setSpacing(10)
        root.addLayout(prev, 1)
        self.lbl_h = self._mk_preview("Horizontal (clase)", 640, 360)
        self.lbl_v = self._mk_preview("Vertical (reel)", 240, 426)
        tip = ("Arrastrá una capa para moverla · rueda = tamaño · "
               "doble click = reiniciar · click derecho = borrar capa")
        for lbl in (self.lbl_h, self.lbl_v):
            lbl.setMouseTracking(True)
            lbl.setCursor(Qt.SizeAllCursor)
            lbl.setToolTip(tip)
            lbl.installEventFilter(self)
        prev.addWidget(self._preview_card("Horizontal (clase)", self.lbl_h, "h"), 1)
        prev.addWidget(self._preview_card("Vertical (reel)", self.lbl_v, "v"), 0)

        self.badge = QLabel("● REC", self.lbl_h)
        self.badge.setStyleSheet(
            "background:rgba(220,30,30,235); color:white; border-radius:4px;"
            " padding:3px 10px; font-weight:bold; font-size:13px;")
        self.badge.hide()

        # ------------------------------------------------ barra inferior
        bar = QHBoxLayout()
        bar.setSpacing(12)
        root.addLayout(bar)

        left = QVBoxLayout()
        left.setSpacing(5)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.btn_preview = QPushButton("Conectar")
        self.btn_preview.setToolTip("Abre pantalla, cámara y audio para ver la preview")
        self.btn_preview.clicked.connect(self.on_preview)
        self.btn_record = QPushButton("● Grabar")
        self.btn_record.setObjectName("rec")
        self.btn_record.clicked.connect(self.on_record)
        self.btn_stop = QPushButton("■ Detener")
        self.btn_stop.clicked.connect(self.on_stop)
        self.btn_stop.setEnabled(False)
        self.lbl_rec = QLabel("")
        self.lbl_rec.setObjectName("rec")
        row.addWidget(self.btn_preview)
        row.addWidget(self.btn_record)
        row.addWidget(self.btn_stop)
        self.btn_editor = QPushButton("Editor")
        self.btn_editor.setToolTip(
            "Abrir una grabación y aplicarle VST3 al mic / re-mezclar el audio")
        self.btn_editor.clicked.connect(self.open_editor)
        row.addWidget(self.btn_editor)
        row.addWidget(self.lbl_rec)
        row.addStretch(1)
        self.lbl_status = QLabel("Listo.")
        self.lbl_status.setObjectName("status")
        left.addLayout(row)
        left.addWidget(self.lbl_status)
        bar.addLayout(left, 1)

        self.meter_card = QFrame()
        self.meter_card.setObjectName("card")
        self.meter_card.setFixedWidth(320)
        mv = QVBoxLayout(self.meter_card)
        mv.setContentsMargins(14, 10, 14, 12)
        mv.setSpacing(4)
        mv.addWidget(self._sect("Niveles"))
        self.meter_box = QVBoxLayout()
        self.meter_box.setSpacing(0)
        mv.addLayout(self.meter_box)
        self.meters = {}
        self._meter_timer = QTimer(self)
        self._meter_timer.setInterval(50)
        self._meter_timer.timeout.connect(self._poll_meters)
        self._meter_empty = self._hint("Sin audio seleccionado")
        self.meter_box.addWidget(self._meter_empty)
        bar.addWidget(self.meter_card)

        self.timer = QTimer(self)          # reloj de grabacion
        self.timer.timeout.connect(self._tick)
        self.blink = QTimer(self)          # parpadeo REC
        self.blink.timeout.connect(self._blink)

        self.resize(1600, 1000)
        self.setMinimumSize(1100, 720)

    # ---------------------------------------------------------------- widgets
    def _card(self, title):
        f = QFrame()
        f.setObjectName("card")
        lay = QVBoxLayout(f)
        lay.setContentsMargins(16, 10, 16, 12)
        lay.setSpacing(7)
        if title:
            lay.addWidget(self._sect(title))
        return f, lay

    def _sect(self, text):
        l = QLabel(text.upper())
        l.setObjectName("sect")
        return l

    def _hint(self, text):
        l = QLabel(text)
        l.setObjectName("hint")
        return l

    def _preview_card(self, title, lbl, which):
        f = QFrame()
        f.setObjectName("prev")
        lay = QVBoxLayout(f)
        lay.setContentsMargins(9, 5, 9, 9)
        lay.setSpacing(3)
        head = QHBoxLayout()
        head.setSpacing(6)
        t = QLabel(title.upper())
        t.setObjectName("sect")
        head.addWidget(t)
        head.addStretch(1)
        for text, tip, fn in (
                ("+ cámara", "Agregar una capa de cámara",
                 lambda w=which: self.add_layer(w, "cam")),
                ("+ pantalla", "Agregar una capa de pantalla",
                 lambda w=which: self.add_layer(w, "screen")),
                ("↺", "Auto encaje: vuelve al encuadre por defecto",
                 lambda w=which: self.reset_scene(w))):
            b = QPushButton(text)
            b.setObjectName("mini")
            b.setToolTip(tip)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(fn)
            head.addWidget(b)
        lay.addLayout(head)
        lay.addWidget(lbl, 1)
        return f

    def _toggle_adv(self, on):
        self.panel_adv.setVisible(bool(on))
        self.btn_adv.setText("Ocultar ajustes" if on else "Ajustes finos")

    def _mk_preview(self, title, w, h):
        lbl = QLabel(title + "\n(sin señal)")
        lbl._title = title
        lbl.setMinimumSize(w, h)
        lbl.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        lbl.setAlignment(Qt.AlignCenter)
        lbl.setStyleSheet("background:transparent;color:#6d7278;font-size:12px;")
        return lbl

    # ---------------------------------------------------------------- niveles
    def _setup_meters(self, cfg):
        while self.meter_box.count():
            it = self.meter_box.takeAt(0)
            w = it.widget()
            if w is not None:
                w.setParent(None)
        self.meters = {}
        specs = engine.meter_specs(cfg) if (cfg.get("mics") or cfg.get("loopback")) else []
        if not specs:
            self.meter_box.addWidget(self._hint("Sin audio seleccionado"))
            self._meter_timer.stop()
            return
        mdir = engine.meter_dir(cfg["output_dir"])
        for key, label, name in specs:
            bar = MeterBar(label)
            self.meter_box.addWidget(bar)
            self.meters[key] = (mdir / name, bar)

    @staticmethod
    def _read_rms(path):
        try:
            with open(path, "rb") as f:
                f.seek(0, 2)
                n = f.tell()
                f.seek(max(0, n - 4096))
                txt = f.read().decode("ascii", "ignore")
        except Exception:
            return None
        found = re.findall(r"RMS_level=(-?[\d.]+|-?inf)", txt)
        if not found:
            return None
        last = found[-1]
        if "inf" in last:
            return -90.0
        try:
            return float(last)
        except ValueError:
            return None

    def _poll_meters(self):
        for path, bar in self.meters.values():
            db = self._read_rms(path)
            if db is not None:
                bar.set_db(db)

    def reset_meters(self):
        self._meter_timer.stop()
        for _p, bar in self.meters.values():
            bar.set_db(None)

    def _on_duck_changed(self, _v):
        """Guarda el valor del fader al instante y avisa cuándo se aplica."""
        self.cfg.update({
            "duck_threshold": round(self.f_thr.value(), 3),
            "duck_ratio": int(self.f_ratio.value()),
            "duck_attack": int(self.f_att.value()),
            "duck_release": int(self.f_rel.value()),
        })
        engine.save_config(self.cfg)
        if self.state == "recording":
            self.lbl_status.setText(
                f"Ducking: umbral {self.cfg['duck_threshold']:.3f} · "
                f"ratio {self.cfg['duck_ratio']} — se aplica al próximo inicio.")

    # ---------------------------------------------------------------- config <-> UI
    def _load_cfg_into_ui(self):
        self.sp_seg.setValue(int(self.cfg["segment_minutes"]))
        self.sp_cq.setValue(int(self.cfg["quality_cq"]))
        self.cmb_pvq.setCurrentIndex(
            1 if self.cfg.get("preview_quality", "alta") == "rapida" else 0)
        self.chk_stems.setChecked(bool(self.cfg.get("record_stems")))
        self.chk_duck.setChecked(bool(self.cfg["use_ducking"]))
        self.chk_overlay.setChecked(bool(self.cfg.get("show_overlay", True)))
        self.chk_follow.setChecked(bool(self.cfg.get("follow_mouse")))
        self.sp_follow.setValue(
            int(round(float(self.cfg.get("follow_zoom", 0.6)) * 100)))
        self.f_thr.setValue(float(self.cfg["duck_threshold"]))
        self.f_ratio.setValue(int(self.cfg["duck_ratio"]))
        self.f_att.setValue(int(self.cfg["duck_attack"]))
        self.f_rel.setValue(int(self.cfg["duck_release"]))
        self.ed_out.setText(str(self.cfg["output_dir"]))

    def collect_cfg(self):
        loop = self.cmb_loop.currentText()
        loop = "" if loop == NO_LOOP else loop
        mics = []
        for i in range(self.lst_mics.count()):
            it = self.lst_mics.item(i)
            if it.checkState() == Qt.Checked and it.text() != loop:
                mics.append(it.text())
        cam = self.cmb_cam.currentText()
        cam = "" if cam == NO_CAM else cam
        src = self.cmb_src.currentText()
        is_win = self.cmb_src.currentIndex() > 0
        self.cfg.update({
            "capture_mode": "window" if is_win else "screen",
            "window_title": src if is_win else "",
            "camera": cam,
            "mics": mics,
            "loopback": loop,
            "use_ducking": self.chk_duck.isChecked(),
            "duck_threshold": round(self.f_thr.value(), 3),
            "duck_ratio": int(self.f_ratio.value()),
            "duck_attack": int(self.f_att.value()),
            "duck_release": int(self.f_rel.value()),
            "follow_mouse": self.chk_follow.isChecked(),
            "follow_zoom": round(self.sp_follow.value() / 100.0, 3),
            "show_overlay": self.chk_overlay.isChecked(),
            "segment_minutes": self.sp_seg.value(),
            "quality_cq": self.sp_cq.value(),
            "preview_quality": self.cmb_pvq.currentData(),
            "record_stems": self.chk_stems.isChecked(),
            "output_dir": self.ed_out.text().strip() or engine.DEFAULTS["output_dir"],
        })
        return self.cfg

    # ---------------------------------------------------------------- devices
    def reload_windows(self):
        cur = self.cmb_src.currentText()
        try:
            wins = engine.list_windows()
        except Exception:
            wins = []
        self.cmb_src.blockSignals(True)
        self.cmb_src.clear()
        self.cmb_src.addItem("Pantalla completa (todo)")
        self.cmb_src.addItems(wins)
        if cur in wins:
            self.cmb_src.setCurrentText(cur)
        elif self.cfg.get("capture_mode") == "window" and self.cfg.get("window_title") in wins:
            self.cmb_src.setCurrentText(self.cfg["window_title"])
        self.cmb_src.blockSignals(False)

    def refresh_devices(self):
        if self.state != "idle":
            return
        self.btn_refresh.setEnabled(False)
        self.btn_preview.setEnabled(False)
        self.btn_record.setEnabled(False)
        self.lbl_status.setText("Buscando dispositivos… (10-15 s)")
        self.loader = DeviceLoader()
        self.loader.done.connect(self._devices_ready)
        self.loader.start()

    def _devices_ready(self, videos, audios):
        self.btn_refresh.setEnabled(True)
        self.btn_preview.setEnabled(True)
        self.btn_record.setEnabled(True)
        if not videos and not audios:
            self.lbl_status.setText("No encontré dispositivos (¿ffmpeg en PATH?)")
            return

        cur_cam = self.cfg.get("camera", "")
        self.cmb_cam.blockSignals(True)
        self.cmb_cam.clear()
        self.cmb_cam.addItem(NO_CAM)
        self.cmb_cam.addItems(videos)
        if cur_cam in videos:
            self.cmb_cam.setCurrentText(cur_cam)
        self.cmb_cam.blockSignals(False)

        cur_loop = self.cfg.get("loopback", "")
        self.cmb_loop.blockSignals(True)
        self.cmb_loop.clear()
        self.cmb_loop.addItem(NO_LOOP)
        self.cmb_loop.addItems(audios)
        if cur_loop in audios:
            self.cmb_loop.setCurrentText(cur_loop)
        self.cmb_loop.blockSignals(False)

        sel = set(self.cfg.get("mics", []))
        self.lst_mics.clear()
        for a in audios:
            it = QListWidgetItem(a)
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked if a in sel else Qt.Unchecked)
            self.lst_mics.addItem(it)

        self.lbl_status.setText(f"{len(videos)} cámaras, {len(audios)} audios. Conectando preview…")
        self.reload_windows()
        if self._auto_preview_pending and self.state == "idle":
            self._auto_preview_pending = False
            QTimer.singleShot(250, self.on_preview)

    def pick_dir(self):
        d = QFileDialog.getExistingDirectory(self, "Carpeta de grabaciones", self.ed_out.text())
        if d:
            self.ed_out.setText(d)

    # ---------------------------------------------------------------- proceso
    def _stop_proc(self):
        if self.reader:
            self.reader.stop()
        if self.proc:
            try:
                self.proc.stdin.write(b"q")
                self.proc.stdin.flush()
            except Exception:
                pass
            try:
                self.proc.wait(timeout=8)
            except Exception:
                try:
                    self.proc.kill()
                except Exception:
                    pass
        if self.reader:
            self.reader.wait(2000)
            self.reader = None
        self.proc = None
        if self.logf:
            try:
                self.logf.close()
            except Exception:
                pass
            self.logf = None

    def _preview_tile_h(self, cfg=None):
        """Alto del tile de preview: el que necesita la GUI para mostrar bien.

        En modo "alta" pedimos un tile que cubra la label horizontal con
        margen, para que al escalar no se pixele.
        """
        cfg = cfg or self.cfg
        if cfg.get("preview_quality", "alta") != "alta":
            return int(cfg.get("preview_h", 400))
        lbl = self.lbl_h
        h = max(360, int(lbl.height() * 1.15))
        return min(h, 900)

    def _start(self, recording):
        if self._starting:
            return
        self._starting = True
        try:
            self._start_proc(recording)
        finally:
            self._starting = False

    def _start_proc(self, recording):
        self._stop_proc()
        time.sleep(1.2 if recording else 0.35)  # soltar dshow y reabrir

        cfg = self.collect_cfg()
        engine.save_config(cfg)
        out = Path(cfg["output_dir"])
        out.mkdir(parents=True, exist_ok=True)
        self._t_start = time.time()
        if self._mouse_log:
            try:
                self._mouse_log.close()
            except Exception:
                pass
            self._mouse_log = None
        if recording and cfg.get("follow_mouse"):
            try:
                self._mouse_log = open(out / "mouse_path.jsonl", "w", encoding="utf-8")
            except Exception:
                self._mouse_log = None

        if not engine.have_ffmpeg():
            QMessageBox.critical(self, "Falta ffmpeg", "No encuentro ffmpeg en el PATH.")
            self._set_idle()
            return

        cmd, _has_audio, self.dims = engine.build_cmd(
            cfg, recording, out, preview_h=self._preview_tile_h(cfg))
        wH, wV, wC, ph, tileW = self.dims

        self.logf = open(out / "recorder.log", "a", encoding="utf-8")
        self.logf.write(f"\n--- {time.ctime()} ---\n{' '.join(cmd)}\n")
        self.logf.flush()

        self.proc = subprocess.Popen(
            cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.logf,
            bufsize=0, creationflags=engine.NO_WINDOW,
        )

        # verificar que arranco
        QApplication.processEvents()
        time.sleep(0.6)
        QApplication.processEvents()
        if self.proc is None or self.proc.poll() is not None:
            self._stop_proc()
            QMessageBox.critical(
                self, "ffmpeg no arrancó",
                "No pudo abrir los dispositivos.\nMirá recorder.log en la carpeta de salida.\n"
                "Probá con otro dispositivo o sin loopback.",
            )
            self._set_idle()
            return

        self.reader = PreviewReader(self.proc, tileW * ph * 3, tileW, ph)
        self.reader.got.connect(self.on_frame)
        self.reader.start()

        # medidores de nivel (se alimentan de los archivos que escribe ffmpeg)
        self._setup_meters(cfg)
        if self.meters:
            self._meter_timer.start()

        if recording:
            self.state = "recording"
            self.elapsed = 0
            self.timer.start(1000)
            self.blink.start(600)
            self.badge.show()
            self.badge.setText("● REC")
            self._place_badge()
            self.lbl_status.setText("Grabando…")
            self.btn_record.setEnabled(False)
            self.btn_preview.setEnabled(False)
        else:
            self.state = "preview"
            self.lbl_status.setText("Preview conectado.")
            self.btn_record.setEnabled(True)
            self.btn_preview.setEnabled(False)
        self.btn_stop.setEnabled(True)
        self.btn_refresh.setEnabled(False)
        self._lock_inputs(True)

        # ventana flotante
        if self.chk_overlay.isChecked():
            self._ov_slide = False
            self.overlay.place_bottom_right()
            self.overlay.set_rec(recording, self._ov_text(), "H + V")
            self.overlay.show()
            self.overlay.exclude_from_capture()

    def _set_idle(self):
        self.state = "idle"
        self.timer.stop()
        self.reset_meters()
        self.blink.stop()
        self._save_debounce.stop()
        if self._ov_anim:
            self._ov_anim.stop()
        self._ov_slide = False
        try:
            self.overlay.hide()
        except Exception:
            pass
        if self._mouse_log:
            try:
                self._mouse_log.close()
            except Exception:
                pass
            self._mouse_log = None
        self.badge.hide()
        self.setWindowTitle("AutoEditor — Grabador de clases y reels")
        self.lbl_rec.setText("")
        self.btn_stop.setEnabled(False)
        self.btn_record.setEnabled(True)
        self.btn_preview.setEnabled(True)
        self.btn_refresh.setEnabled(True)
        self._lock_inputs(False)
        self.lbl_h.clear(); self.lbl_h.setText(self.lbl_h._title + "\n(sin señal)")
        self.lbl_v.clear(); self.lbl_v.setText(self.lbl_v._title + "\n(sin señal)")
        self.lbl_status.setText("Listo.")

    def _lock_inputs(self, on):
        # Los faders de ducking y ajustes cosméticos no afectan la grabación en curso:
        # solo se aplican al próximo inicio, así que quedan siempre editables.
        for w in (self.cmb_cam, self.cmb_loop, self.lst_mics, self.sp_seg,
                  self.sp_cq, self.chk_stems, self.ed_out, self.cmb_src,
                  self.btn_wrefresh):
            w.setEnabled(not on)

    # ---------------------------------------------------------------- acciones
    def on_preview(self):
        self._start(recording=False)

    def on_record(self):
        self._start(recording=True)

    def on_stop(self):
        self._stop_proc()
        self._set_idle()

    def open_editor(self):
        self.cfg = self.collect_cfg()
        dlg = EditorDialog(self, self.cfg)
        dlg.exec()

    def _tick(self):
        self.elapsed += 1
        m, s = divmod(self.elapsed, 60)
        h, m = divmod(m, 60)
        self.lbl_status.setText(f"Grabando…  {h:02}:{m:02}:{s:02}")
        self.badge.setText(f"● REC  {h:02}:{m:02}:{s:02}")
        self.setWindowTitle(f"● REC {h:02}:{m:02}:{s:02} — AutoEditor")

    def _blink(self):
        self.rec_on = not self.rec_on
        self.badge.setVisible(self.rec_on)
        self.lbl_rec.setText("● REC" if self.rec_on else "")

    # ---------------------------------------------------------------- frame
    def on_frame(self, img):
        wH, wV, wC, ph, tileW = self.dims
        self._t_h = img.copy(QRect(0, 0, wH, ph))
        self._t_b = img.copy(QRect(wH, 0, wV, ph))
        self._t_c = img.copy(QRect(wH + wV, 0, wC, ph)) if wC else None
        if self.cfg.get("follow_mouse"):
            self._follow_step()
        self._refresh_previews()
        if self.overlay.isVisible():
            self.overlay.set_frames(self._img_h, self._img_v)
            self.overlay.set_rec(self.state == "recording", self._ov_text(), "H + V")
            if self.state == "recording":
                self._log_mouse()

    def _ov_text(self):
        if self.state != "recording":
            return "PREVIEW"
        m, s = divmod(self.elapsed, 60)
        h, m = divmod(m, 60)
        return f"{h:02}:{m:02}:{s:02}" if h else f"{m:02}:{s:02}"

    # ---------------------------------------------------------------- escenas
    def _scene_for(self, which):
        scene = engine.scene_layers(self.cfg, which)
        wH, wV, _wC, ph, _t = self.dims
        fw, fh = (wH, ph) if which == "h" else (wV, ph)
        aspect = engine.scene_aspect(which)
        if self.cfg.get("follow_mouse"):
            z = float(self.cfg.get("follow_zoom", 0.6))
            fx, fy = self._follow_pos
            for L in scene:
                if L.get("src") == "screen":
                    L["w"], L["x"], L["y"] = z, fx, fy
        else:
            # ninguna capa puede quedar fuera del lienzo
            for L in scene:
                if L.get("src") == "backdrop":
                    continue
                a = 16 / 9 if L.get("src") == "screen" else aspect
                engine.clamp_layer(L, fw, fh, a)
        return scene

    def _follow_step(self):
        scr = QApplication.primaryScreen().geometry()
        p = QCursor.pos()
        nx = (p.x() - scr.x()) / max(1, scr.width())
        ny = (p.y() - scr.y()) / max(1, scr.height())
        fx, fy = self._follow_pos
        a = 0.32
        self._follow_pos = (fx + (nx - fx) * a, fy + (ny - fy) * a)

    def _cam_src_rect(self, aspect=16 / 9):
        """Rect del tile de cámara que encaja con el aspect pedido.

        El tile de cámara llega en 16:9 (centrado verticalmente en el tile
        alto). Si la escena es vertical (9:16), recortamos la franja central
        de la cámara para no deformarla.
        """
        wH, wV, wC, ph, tileW = self.dims
        if not wC:
            return QRect(0, 0, 0, 0)
        # el tile de camara tiene 16:9 y esta centrado en el alto
        ch = _even_local(wC * 9 / 16)
        ch = min(ch, ph)
        top = (ph - ch) // 2
        want_h = int(round(wC / aspect))
        if want_h <= ch:
            y = top + (ch - want_h) // 2
            return QRect(0, y, wC, want_h)
        want_w = int(round(ch * aspect))
        x = (wC - want_w) // 2
        return QRect(x, top, want_w, ch)

    def _compose(self, which):
        """Compone la escena en un QImage.

        Los tiles vienen a full resolucion (1920x1080) pero componemos a una
        resolucion de trabajo para no quemar CPU: la GUI reescala igual.
        """
        wH, wV, wC, ph, tileW = self.dims
        fw, fh = (wH, ph) if which == "h" else (wV, ph)
        aspect = engine.scene_aspect(which)
        # resolver de trabajo: como maximo ~1280 de ancho
        MAXW = 1280
        scale = min(1.0, MAXW / float(fw)) if fw else 1.0
        cw, ch = max(2, int(fw * scale)), max(2, int(fh * scale))
        img = QImage(cw, ch, QImage.Format_RGB32)
        img.fill(QColor(0, 0, 0))
        p = QPainter(img)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        p.setRenderHint(QPainter.Antialiasing, True)
        cam_src = self._cam_src_rect(aspect) if self._t_c is not None else None
        rects = []
        for i, L in enumerate(self._scene_for(which)):
            kind = L.get("src")
            if kind == "backdrop":
                if self._t_b is not None:
                    p.drawImage(QRectF(0, 0, cw, ch), self._t_b)
                continue
            src = self._t_h if kind == "screen" else self._t_c
            # la pantalla es siempre 16:9: en la escena vertical se recorta
            # para no deformarla (la cámara sí usa el aspect del lienzo)
            if kind == "screen":
                x, y, w, h = engine.layer_rect_px(L, fw, fh, 16 / 9)
            else:
                x, y, w, h = engine.layer_rect_px(L, fw, fh, aspect)
            r = QRectF(x * scale, y * scale, w * scale, h * scale)
            if src is None:
                p.setPen(QPen(QColor(255, 140, 26, 170), 1, Qt.DashLine))
                p.setBrush(QColor(0, 0, 0, 110))
                p.drawRoundedRect(r, 5, 5)
                p.setPen(QColor(210, 210, 210))
                f = QFont(); f.setPointSize(8); p.setFont(f)
                p.setFont(f)
                p.drawText(r, Qt.AlignCenter,
                           "sin cámara\n(no se graba)")
                continue
            if kind == "cam" and cam_src is not None:
                p.drawImage(r, src, QRectF(cam_src))
            else:
                p.drawImage(r, src)
            if (self._drag and self._drag["which"] == which
                    and self._drag["idx"] == i):
                p.setPen(QPen(QColor(255, 140, 26), 2))
                p.setBrush(Qt.NoBrush)
                p.drawRect(r)
            rects.append((i, r))
        p.end()
        return img, rects

    def _refresh_previews(self):
        if self._t_h is None:
            return
        self._img_h, self._rects_h = self._compose("h")
        self._img_v, self._rects_v = self._compose("v")
        self.lbl_h.setPixmap(QPixmap.fromImage(self._img_h).scaled(
            self.lbl_h.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))
        self.lbl_v.setPixmap(QPixmap.fromImage(self._img_v).scaled(
            self.lbl_v.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))

    # ---------------------------------------------------------------- mouse sobre preview
    def _label_geom(self, which):
        wH, wV, wC, ph, tileW = self.dims
        fw, fh = (wH, ph) if which == "h" else (wV, ph)
        lbl = self.lbl_h if which == "h" else self.lbl_v
        lw, lh = max(1, lbl.width()), max(1, lbl.height())
        sc = min(lw / fw, lh / fh)
        dw, dh = fw * sc, fh * sc
        return (lw - dw) / 2.0, (lh - dh) / 2.0, dw, dh, fw, fh

    def _hit(self, which, pos):
        ox, oy, dw, dh, fw, fh = self._label_geom(which)
        if dw <= 0 or dh <= 0:
            return None
        nx = (pos.x() - ox) / dw
        ny = (pos.y() - oy) / dh
        aspect = engine.scene_aspect(which)
        scene = self._scene_for(which)
        for i in range(len(scene) - 1, -1, -1):
            L = scene[i]
            if L.get("src") == "backdrop":
                continue
            x, y, w, h = engine.layer_rect(L, fw, fh, aspect)
            if x <= nx * fw <= x + w and y <= ny * fh <= y + h:
                return i
        return None

    def _scene_key(self, which):
        return "scene_h" if which == "h" else "scene_v"

    def _reset_layer(self, which, idx):
        key = self._scene_key(which)
        scene = self.cfg[key]
        defaults = engine.SCENE_H if which == "h" else engine.SCENE_V
        if idx is None or not (0 <= idx < len(scene)):
            self.reset_scene(which)
            return
        src = scene[idx].get("src")
        base = next((dict(L) for L in defaults if L.get("src") == src), None)
        if base:
            scene[idx] = base
            self.lbl_status.setText("Capa reiniciada.")
        self._refresh_previews()
        engine.save_config(self.cfg)

    def reset_scene(self, which):
        if self.state == "recording":
            return
        key = self._scene_key(which)
        base = engine.SCENE_H if which == "h" else engine.SCENE_V
        self.cfg[key] = [dict(L) for L in base]
        self._refresh_previews()
        engine.save_config(self.cfg)
        self.lbl_status.setText("Escena reiniciada (auto encaje).")

    def add_layer(self, which, src):
        if self.state == "recording":
            self.lbl_status.setText("Pará la grabación para editar la escena.")
            return
        if src == "cam" and self._t_c is None:
            self.lbl_status.setText("No hay cámara activa para duplicar.")
            return
        key = self._scene_key(which)
        L = ({"src": "cam", "x": 0.5, "y": 0.5, "w": 0.45} if src == "cam"
             else {"src": "screen", "x": 0.5, "y": 0.5, "w": 0.8})
        self.cfg[key].append(L)
        self._refresh_previews()
        engine.save_config(self.cfg)
        self.lbl_status.setText("Capa agregada. Arrastrala en el preview.")

    def on_follow_toggled(self, on):
        self.cfg["follow_mouse"] = bool(on)
        if on:
            self._follow_pos = (0.5, 0.5)
        engine.save_config(self.cfg)
        self._refresh_previews()
        if self.state != "idle":
            self.lbl_status.setText(
                "Siguiendo el mouse (solo vista previa)." if on else "Seguimiento apagado.")

    def _on_follow_zoom(self, v):
        self.cfg["follow_zoom"] = round(v / 100.0, 3)
        self._save_debounce.start(400)

    def _log_mouse(self):
        if self._mouse_log is None or not self.cfg.get("follow_mouse"):
            return
        try:
            t = round(time.time() - self._t_start, 2)
            fx, fy = self._follow_pos
            self._mouse_log.write(
                '{"t": %.2f, "x": %.4f, "y": %.4f}\n' % (t, fx, fy))
            self._mouse_log.flush()
        except Exception:
            pass

    def eventFilter(self, obj, ev):
        if obj is self.lbl_h:
            which = "h"
        elif obj is self.lbl_v:
            which = "v"
        else:
            return super().eventFilter(obj, ev)
        if self.state == "idle":
            return super().eventFilter(obj, ev)
        t = ev.type()
        follow = bool(self.cfg.get("follow_mouse"))

        if t == QEvent.MouseButtonPress and ev.button() == Qt.LeftButton:
            if follow:
                self.lbl_status.setText(
                    "Seguir el mouse está activo: apagalo para mover capas a mano.")
                return True
            idx = self._hit(which, ev.position())
            if idx is None:
                return True
            ox, oy, dw, dh, fw, fh = self._label_geom(which)
            nx = (ev.position().x() - ox) / dw
            ny = (ev.position().y() - oy) / dh
            L = self.cfg[self._scene_key(which)][idx]
            self._drag = {"which": which, "idx": idx,
                          "dx": float(L.get("x", 0.5)) - nx,
                          "dy": float(L.get("y", 0.5)) - ny}
            # el offset se recalcula sobre la posición ya acotada de la capa,
            # así el arrastre arranca exactamente donde está el cap
            aspect = engine.scene_aspect(which)
            engine.clamp_layer(L, fw, fh, aspect)
            self._drag["dx"] = float(L.get("x", 0.5)) - nx
            self._drag["dy"] = float(L.get("y", 0.5)) - ny
            self._refresh_previews()
            return True

        if t == QEvent.MouseMove and self._drag and self._drag["which"] == which:
            ox, oy, dw, dh, fw, fh = self._label_geom(which)
            nx = (ev.position().x() - ox) / dw
            ny = (ev.position().y() - oy) / dh
            L = self.cfg[self._scene_key(which)][self._drag["idx"]]
            L["x"] = nx + self._drag["dx"]
            L["y"] = ny + self._drag["dy"]
            # mantener la capa dentro del lienzo (no se sale de los márgenes)
            engine.clamp_layer(L, fw, fh, engine.scene_aspect(which))
            self._refresh_previews()
            return True

        if t == QEvent.MouseButtonRelease and self._drag:
            self._drag = None
            self._refresh_previews()
            engine.save_config(self.cfg)
            self.lbl_status.setText("Encuadre guardado.")
            return True

        if t == QEvent.MouseButtonPress and ev.button() == Qt.RightButton:
            idx = self._hit(which, ev.position())
            scene = self.cfg[self._scene_key(which)]
            if idx is not None and len(scene) > 1:
                del scene[idx]
                self._refresh_previews()
                engine.save_config(self.cfg)
                self.lbl_status.setText("Capa borrada.")
            return True

        if t == QEvent.MouseButtonDblClick:
            self._reset_layer(which, self._hit(which, ev.position()))
            return True

        if t == QEvent.Wheel and not follow:
            idx = self._hit(which, ev.position())
            if idx is None:
                return True
            L = self.cfg[self._scene_key(which)][idx]
            f = 1.08 if ev.angleDelta().y() > 0 else (1 / 1.08)
            L["w"] = round(min(max(float(L.get("w", 1.0)) * f, 0.05), 3.0), 4)
            # al agrandar, la capa no puede salirse del lienzo
            ox, oy, dw, dh, fw, fh = self._label_geom(which)
            engine.clamp_layer(L, fw, fh, engine.scene_aspect(which))
            self._refresh_previews()
            self._save_debounce.start(400)
            return True

        return super().eventFilter(obj, ev)

    # ---------------------------------------------------------------- ventanita flotante
    def _overlay_watch(self):
        if not self.overlay.isVisible() or self.state == "idle":
            return
        near = self.overlay.frameGeometry().adjusted(-14, -14, 14, 14).contains(QCursor.pos())
        if near and not self._ov_slide:
            self._ov_slide = True
            self._slide_overlay(self.overlay.hidden_pos())
        elif not near and self._ov_slide and not self._ov_back.isActive():
            self._ov_back.start(1100)

    def _overlay_back(self):
        if not self.overlay.isVisible():
            return
        self._ov_slide = False
        self._slide_overlay(self.overlay.home_pos())

    def _slide_overlay(self, to):
        if self._ov_anim:
            self._ov_anim.stop()
        self._ov_anim = QPropertyAnimation(self.overlay, b"pos", self)
        self._ov_anim.setDuration(240)
        self._ov_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._ov_anim.setStartValue(self.overlay.pos())
        self._ov_anim.setEndValue(to)
        self._ov_anim.start()

    # ---------------------------------------------------------------- varios
    def _place_badge(self):
        b = getattr(self, "badge", None)
        if b is None:
            return
        b.adjustSize()
        b.move(self.lbl_h.width() - b.width() - 12,
               self.lbl_h.height() - b.height() - 12)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._place_badge()

    def closeEvent(self, e):
        for t in (self._ov_watch, self._ov_back):
            try:
                t.stop()
            except Exception:
                pass
        self._stop_proc()
        try:
            self.overlay.close()
        except Exception:
            pass
        super().closeEvent(e)


def main():
    app = QApplication(sys.argv)
    app.setStyleSheet(STYLE)
    w = MainWindow()
    w.show()
    return app.exec()


if __name__ == "__main__":
    if "--selfcheck" in sys.argv:
        app = QApplication(sys.argv)
        w = MainWindow()
        w._stop_proc()
        print("SELFCHECK OK — dims", w.dims)
        sys.exit(0)
    raise SystemExit(main())
