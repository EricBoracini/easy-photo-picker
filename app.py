"""Easy Photo Picker — local desktop photo culling."""
from __future__ import annotations

import argparse
from collections import OrderedDict
from dataclasses import replace
from pathlib import Path
import json
import os
import sys

from PIL.ImageQt import ImageQt
from PySide6.QtCore import (Qt, QSize, QRect, QPoint, QObject, Signal, QRunnable,
                            QThreadPool, QTimer, QAbstractListModel, QModelIndex, QEvent)
from PySide6.QtGui import (QColor, QPainter, QPen, QPixmap, QImage, QFont, QKeySequence,
                           QShortcut, QCursor, QIcon)
from PySide6.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout,
    QHBoxLayout, QLabel, QPushButton, QToolButton, QComboBox, QLineEdit, QSlider,
    QListView, QStyledItemDelegate, QStyle, QAbstractItemView, QStackedWidget,
    QFileDialog, QMessageBox, QMenu, QFrame, QButtonGroup, QDialog, QTextBrowser,
    QProgressDialog, QSplitter)

from backend import Photo, Store, scan_folder, matches, decode_image, image_cache_key
from metadata_panel import MetadataPanel

COLORS = {"red": "#ed6b70", "yellow": "#e7bd62", "green": "#69b89b",
          "blue": "#70a9e8", "purple": "#b08bda"}
COLOR_NAMES = {"none": "Sem cor", "red": "Vermelho", "yellow": "Amarelo",
               "green": "Verde", "blue": "Azul", "purple": "Roxo"}
FLAG_NAMES = {"none": "Sem bandeira", "picked": "✓ Picked", "rejected": "× Rejeitada"}
DATA = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "EasyPhotoPicker"

STYLE = """
QWidget { background:#202226; color:#dededc; font-family:'Segoe UI'; font-size:12px; }
QMainWindow { background:#191b1e; }
QFrame#header, QFrame#filters, QFrame#actions { background:#26282d; border-bottom:1px solid #36383e; }
QLabel { background:transparent; }
QLabel#brand { font-size:18px; font-weight:600; color:#f3f1ec; }
QLabel#muted { color:#9599a2; }
QLabel#folder { color:#c0c3cb; }
QPushButton,QToolButton { background:#30333a; border:1px solid #42454d; border-radius:6px; padding:7px 11px; }
QPushButton:hover,QToolButton:hover { background:#3e424b; border-color:#6a707b; }
QPushButton:checked,QToolButton:checked { background:#48564f; color:#e4f1e6; border-color:#87a88e; }
QPushButton:disabled { color:#70747c; }
QPushButton#primary { background:#ccd8bf; color:#20271f; border-color:#ccd8bf; font-weight:600; }
QPushButton#primary:hover { background:#e0ead5; }
QComboBox,QLineEdit { background:#1d1f23; border:1px solid #44474f; border-radius:5px; padding:6px 9px; }
QComboBox::drop-down { border:0; width:20px; }
QComboBox QAbstractItemView { background:#2c2f35; selection-background-color:#48564f; }
QListView { border:0; outline:none; background:#1b1d21; }
QScrollBar:vertical { background:#22242a; width:11px; margin:0; }
QScrollBar:horizontal { background:#22242a; height:11px; margin:0; }
QScrollBar::handle { background:#535762; border-radius:5px; min-height:25px; min-width:25px; }
QScrollBar::add-line,QScrollBar::sub-line { width:0; height:0; }
QMenu { background:#2b2e34; border:1px solid #555963; padding:6px; }
QMenu::item { padding:8px 24px; border-radius:4px; }
QMenu::item:selected { background:#48564f; }
QMenu::item:disabled { color:#777b83; }
QSlider::groove:horizontal { background:#444851; height:3px; border-radius:1px; }
QSlider::handle:horizontal { background:#d0d8c5; width:12px; margin:-5px 0; border-radius:6px; }
QToolTip { background:#383d45; color:#fff; border:1px solid #626976; padding:5px; }
QMessageBox,QDialog { background:#26282d; }
"""


class Signals(QObject):
    done = Signal(object)


class Job(QRunnable):
    def __init__(self, fn):
        super().__init__()
        self.fn = fn
        self.signals = Signals()

    def run(self):
        try:
            result = self.fn()
        except Exception as exc:
            result = exc
        self.signals.done.emit(result)


class Images(QObject):
    ready = Signal(str, int)

    def __init__(self, data_dir):
        super().__init__()
        self.cache_dir = Path(data_dir) / "thumbnails"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(3)
        self.large_pool = QThreadPool(self)
        self.large_pool.setMaxThreadCount(1)
        self.cache = OrderedDict()
        self.pending = {}
        self.cost = 0

    def request(self, path, size=480):
        key = (path, size)
        if key in self.cache:
            self.cache.move_to_end(key)
            return self.cache[key]
        if key not in self.pending:
            def load():
                disk = None
                if size == 480:
                    disk = self.cache_dir / (image_cache_key(path, size) + ".png")
                    meta = disk.with_suffix(".json")
                    if disk.exists() and meta.exists():
                        im = QImage(str(disk))
                        if not im.isNull():
                            return im, json.loads(meta.read_text(encoding="utf-8"))["label"], ""
                try:
                    image, label = decode_image(path, size)
                    im = QImage(ImageQt(image)).copy()
                    if disk is not None:
                        # Cache failure must never prevent opening a photo.
                        try:
                            im.save(str(disk), "PNG")
                            meta.write_text(json.dumps({"label": label}), encoding="utf-8")
                        except OSError:
                            pass
                    return im, label, ""
                except Exception as exc:
                    return QImage(), "Erro ao abrir", str(exc)
            job = Job(load)
            self.pending[key] = job
            job.signals.done.connect(lambda result, k=key: self.complete(k, result))
            (self.pool if size == 480 else self.large_pool).start(job, 1 if size > 480 else 0)
        return None

    def complete(self, key, result):
        self.pending.pop(key, None)
        if isinstance(result, Exception):
            result = QImage(), "Erro ao abrir", str(result)
        image, label, error = result
        pix = QPixmap.fromImage(image)
        self.cache[key] = pix, label, error
        self.cost += pix.width() * pix.height() * 4
        while self.cost > 180 * 1024 * 1024 and len(self.cache) > 1:
            _, (old, _, _) = self.cache.popitem(last=False)
            self.cost -= old.width() * old.height() * 4
        self.ready.emit(*key)


class PhotosModel(QAbstractListModel):
    def __init__(self):
        super().__init__()
        self.photos = []

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.photos)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or index.row() >= len(self.photos):
            return None
        photo = self.photos[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            return Path(photo.path).name
        if role == Qt.ItemDataRole.UserRole:
            return photo
        if role == Qt.ItemDataRole.ToolTipRole:
            return f"{photo.path}\n{FLAG_NAMES[photo.flag]} · {photo.rating} estrelas · {COLOR_NAMES[photo.color]}"
        return None

    def reset(self, photos):
        self.beginResetModel()
        self.photos = photos
        self.endResetModel()


class PhotoDelegate(QStyledItemDelegate):
    def __init__(self, images, mode="grid", parent=None):
        super().__init__(parent)
        self.images = images
        self.mode = mode
        self.width = 240

    def sizeHint(self, option, index):
        if self.mode == "strip":
            return QSize(132, 112)
        if self.mode == "list":
            return QSize(700, 88)
        return QSize(self.width, int(self.width * .72) + 48)

    def paint(self, p, option, index):
        photo = index.data(Qt.ItemDataRole.UserRole)
        if photo is None:
            return
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = option.rect.adjusted(5, 5, -5, -5)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        current = bool(option.state & QStyle.StateFlag.State_HasFocus)
        p.setBrush(QColor("#343a3e" if selected else "#25282d"))
        p.setPen(QPen(QColor("#d2dfc1" if selected else "#30343b"), 2 if selected else 1))
        p.drawRoundedRect(r, 6, 6)
        if self.mode == "list":
            image_rect = QRect(r.x()+8, r.y()+7, 100, r.height()-14)
        else:
            image_rect = r.adjusted(8, 8, -8, -34 if self.mode == "strip" else -50)
        p.fillRect(image_rect, QColor("#16181b"))
        if photo.color != "none":
            p.setPen(QPen(QColor(COLORS[photo.color]), 3))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(image_rect.adjusted(-1, -1, 1, 1))
        result = self.images.request(photo.path)
        if result:
            pix, label, error = result
            if not pix.isNull():
                size = pix.size().scaled(image_rect.size()-QSize(6, 6), Qt.AspectRatioMode.KeepAspectRatio)
                dest = QRect(QPoint(), size)
                dest.moveCenter(image_rect.center())
                p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
                p.drawPixmap(dest, pix)
            else:
                p.setPen(QColor("#dc9b91"))
                p.drawText(image_rect, Qt.AlignmentFlag.AlignCenter, "Não foi possível abrir")
        else:
            p.setPen(QColor("#777e89"))
            p.drawText(image_rect, Qt.AlignmentFlag.AlignCenter, "Carregando…")
        if photo.flag != "none":
            badge = QRect(image_rect.x()+5, image_rect.y()+5, 23, 23)
            p.setBrush(QColor("#355e4a" if photo.flag == "picked" else "#713d42"))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawRoundedRect(badge, 4, 4)
            p.setPen(QColor("#ffffff"))
            p.setFont(QFont("Segoe UI", 12, QFont.Weight.Bold))
            p.drawText(badge, Qt.AlignmentFlag.AlignCenter, "✓" if photo.flag == "picked" else "×")
        p.setFont(QFont("Segoe UI", 10 if self.mode != "strip" else 9))
        if self.mode == "list":
            x = image_rect.right()+20
            name_rect = QRect(x, r.y()+15, max(130, r.width()//2-125), 23)
            p.setPen(QColor("#ecebe5"))
            p.drawText(name_rect, Qt.AlignmentFlag.AlignVCenter,
                       p.fontMetrics().elidedText(Path(photo.path).name, Qt.TextElideMode.ElideMiddle, name_rect.width()))
            p.setPen(QColor("#969da7"))
            p.drawText(x, r.y()+54, Path(photo.path).suffix.upper().lstrip("."))
            p.setPen(QColor("#c6d9b9"))
            p.drawText(QRect(r.x()+r.width()//2, r.y(), 120, r.height()), Qt.AlignmentFlag.AlignVCenter, "★"*photo.rating + "☆"*(5-photo.rating))
            p.setPen(QColor(COLORS.get(photo.color, "#a7adb7")))
            p.drawText(QRect(r.right()-230, r.y(), 215, r.height()), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                       FLAG_NAMES[photo.flag] + "   ·   " + COLOR_NAMES[photo.color])
        else:
            p.setPen(QColor("#e0e2dd"))
            name_r = QRect(r.x()+9, image_rect.bottom()+6, r.width()-18, 18)
            p.drawText(name_r, Qt.AlignmentFlag.AlignVCenter,
                       p.fontMetrics().elidedText(Path(photo.path).name, Qt.TextElideMode.ElideMiddle, name_r.width()))
            if self.mode != "strip":
                p.setPen(QColor("#b7c9aa"))
                p.drawText(r.x()+9, r.bottom()-9, "★"*photo.rating + "☆"*(5-photo.rating))
                p.setPen(QColor(COLORS.get(photo.color, "#6f7682")))
                p.drawText(QRect(r.right()-65, r.bottom()-25, 56, 21), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                           "●" if photo.color != "none" else Path(photo.path).suffix[1:].upper())
        if current:
            p.setPen(QPen(QColor("#edf3e6"), 1, Qt.PenStyle.DotLine))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(r.adjusted(3, 3, -3, -3), 4, 4)
        p.restore()


class Viewer(QWidget):
    context = Signal(QPoint)

    def __init__(self, images):
        super().__init__()
        self.images = images
        self.photo = None
        self.background_name = "black"
        self.setMinimumSize(300, 180)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(lambda p: self.context.emit(self.mapToGlobal(p)))

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor({"black": "#08090b", "gray": "#808080", "white": "#ffffff"}[self.background_name]))
        text_color = QColor("#333333" if self.background_name == "white" else "#ececec" if self.background_name == "gray" else "#a6adb7")
        p.setPen(text_color)
        if not self.photo:
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Nenhuma foto neste filtro")
            return
        photo = self.photo
        result = self.images.request(photo.path, 2560)
        if result is None:
            result = self.images.request(photo.path, 480)
        area = self.rect().adjusted(34, 24, -34, -58)
        if result:
            pix, label, error = result
            if pix.isNull():
                p.drawText(area, Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                           "Não foi possível abrir esta foto\n" + error[:250])
            else:
                dest = QRect(QPoint(), pix.size().scaled(area.size(), Qt.AspectRatioMode.KeepAspectRatio))
                dest.moveCenter(area.center())
                p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
                p.drawPixmap(dest, pix)
            label = {"RAW embedded preview": "RAW · prévia embutida", "RAW decoded": "RAW · imagem decodificada"}.get(label, label)
        else:
            p.drawText(area, Qt.AlignmentFlag.AlignCenter, "Abrindo foto…")
            label = "Carregando"
        p.setPen(text_color)
        footer = f"{Path(photo.path).name}    ·    {FLAG_NAMES[photo.flag]}    ·    {'★'*photo.rating}{'☆'*(5-photo.rating)}    ·    {label}"
        p.drawText(self.rect().adjusted(25, 0, -25, -16), Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignHCenter, footer)
        if photo.color != "none":
            p.setBrush(QColor(COLORS[photo.color]))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(QPoint(18, self.height()-24), 5, 5)


class MainWindow(QMainWindow):
    def __init__(self, data_dir=DATA):
        super().__init__()
        self.setWindowTitle("Easy Photo Picker")
        self.setWindowIcon(QIcon(str(Path(__file__).parent / "assets" / "icon.svg")))
        self.resize(1440, 930)
        self.setMinimumSize(1050, 700)
        self.store = Store(Path(data_dir))
        self.images = Images(data_dir)
        self.model = PhotosModel()
        self.photos = []
        self.folder = ""
        self.mode = "grid"
        self.jobs = []
        self.scan_token = 0
        self.syncing = False
        self.busy = False
        self.was_maximized = False
        self.settings_path = Path(data_dir) / "settings.json"
        self.settings = {}
        try:
            self.settings = json.loads(self.settings_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        self.build()
        self.shortcuts()
        self.images.ready.connect(self.image_ready)
        self.fade = QTimer(self)
        self.fade.setSingleShot(True)
        self.fade.timeout.connect(self.hide_overlay)
        QApplication.instance().installEventFilter(self)

    def button(self, text, callback, tooltip="", check=False):
        b = QPushButton(text)
        b.setCheckable(check)
        b.setToolTip(tooltip)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        b.clicked.connect(callback)
        return b

    def frame(self, name, layout):
        f = QFrame()
        f.setObjectName(name)
        f.setLayout(layout)
        layout.setContentsMargins(18, 10, 18, 10)
        layout.setSpacing(8)
        return f

    def build(self):
        root = QWidget()
        self.setCentralWidget(root)
        v = QVBoxLayout(root)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        header = QHBoxLayout()
        brand = QLabel("easy / photo picker")
        brand.setObjectName("brand")
        header.addWidget(brand)
        header.addSpacing(18)
        self.open_button = self.button("Abrir pasta", self.choose_folder, "Escolher pasta de fotos · Ctrl+O")
        self.open_button.setObjectName("primary")
        header.addWidget(self.open_button)
        self.folder_label = QLabel("Sua próxima seleção começa aqui")
        self.folder_label.setObjectName("folder")
        header.addWidget(self.folder_label, 1)
        self.views = QButtonGroup(self)
        for mode, name, key in [("grid", "▦  Grade", "G"), ("list", "☷  Lista", "L"), ("single", "▣  Individual", "E")]:
            b = self.button(name, lambda _, m=mode: self.set_mode(m), f"{name} · {key}", True)
            self.views.addButton(b)
            b.setProperty("mode", mode)
            b.setChecked(mode == "grid")
            header.addWidget(b)
        self.background_button = self.button("◐", self.background, "Fundo preto / cinza / branco · B")
        header.addWidget(self.background_button)
        self.full_button = self.button("⛶  Tela cheia", self.fullscreen, "Tela cheia em qualquer visualização · F")
        header.addWidget(self.full_button)
        header.addWidget(self.button("?", self.help, "Atalhos e instruções"))
        self.header_frame = self.frame("header", header)
        v.addWidget(self.header_frame)

        filters = QHBoxLayout()
        filters.addWidget(QLabel("FILTRAR"))
        self.flag_filter = QComboBox()
        for name, value in [("Todas as bandeiras", "all"), ("✓ Picked", "picked"), ("× Rejeitadas", "rejected"), ("Sem bandeira", "none")]:
            self.flag_filter.addItem(name, value)
        self.flag_filter.currentIndexChanged.connect(self.apply_filters)
        filters.addWidget(self.flag_filter)
        self.star_filter = QComboBox()
        self.star_filter.addItem("Todas as estrelas", -1)
        self.star_filter.addItem("Sem estrelas", 0)
        for i in range(1, 6):
            self.star_filter.addItem("★"*i, i)
        self.star_filter.currentIndexChanged.connect(self.apply_filters)
        filters.addWidget(self.star_filter)
        self.star_rule = QComboBox()
        self.star_rule.addItems(["No mínimo", "Exatamente"])
        self.star_rule.currentIndexChanged.connect(self.apply_filters)
        filters.addWidget(self.star_rule)
        self.color_filter = self.button("Cores ▾", self.color_menu)
        filters.addWidget(self.color_filter)
        self.filter_colors = set()
        filters.addWidget(self.button("Limpar", self.clear_filters))
        self.search = QLineEdit()
        self.search.setPlaceholderText("Buscar pelo nome…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.apply_filters)
        filters.addWidget(self.search, 1)
        filters.addWidget(QLabel("Miniaturas"))
        self.zoom = QSlider(Qt.Orientation.Horizontal)
        self.zoom.setRange(160, 360)
        self.zoom.setValue(240)
        self.zoom.setFixedWidth(105)
        self.zoom.valueChanged.connect(self.thumbnail_size)
        filters.addWidget(self.zoom)
        self.more_button = self.button("•••", self.more_menu, "Restaurar fotos removidas do aplicativo")
        filters.addWidget(self.more_button)
        self.filter_frame = self.frame("filters", filters)
        v.addWidget(self.filter_frame)

        self.stack = QStackedWidget()
        self.grid = self.make_view("grid")
        self.list_view = self.make_view("list")
        self.viewer = Viewer(self.images)
        self.viewer.background_name = self.settings.get("background", "black") if self.settings.get("background") in {"black", "gray", "white"} else "black"
        self.viewer.context.connect(self.context_menu)
        self.stack.addWidget(self.grid)
        self.stack.addWidget(self.list_view)
        self.stack.addWidget(self.viewer)
        self.empty = QWidget()
        ev = QVBoxLayout(self.empty)
        ev.addStretch()
        title = QLabel("Menos distração.\nMais boas fotos.")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setStyleSheet("font-size:36px; font-weight:300; color:#eceee7;")
        ev.addWidget(title)
        self.empty_text = QLabel("Abra uma pasta para começar a escolher.\nRAW, JPEG, PNG, TIFF, HEIC e outros formatos.")
        self.empty_text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_text.setStyleSheet("color:#9da4af; font-size:14px; padding:16px;")
        ev.addWidget(self.empty_text)
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(self.button("Escolher pasta de fotos", self.choose_folder))
        row.addStretch()
        ev.addLayout(row)
        ev.addStretch()
        self.stack.addWidget(self.empty)
        self.stack.setCurrentWidget(self.empty)
        self.metadata = MetadataPanel()
        self.body = QWidget()
        body_layout = QHBoxLayout(self.body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(0)
        self.content_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.content_splitter.setChildrenCollapsible(False)
        self.content_splitter.addWidget(self.stack)
        self.content_splitter.addWidget(self.metadata)
        self.content_splitter.setStretchFactor(0, 1)
        self.content_splitter.setStretchFactor(1, 0)
        self.content_splitter.setSizes([1040, 380])
        body_layout.addWidget(self.content_splitter, 1)
        self.metadata_toggle = self.button("▸", self.toggle_metadata, "Abrir / fechar metadados · I")
        self.metadata_toggle.setFixedWidth(25)
        self.metadata_toggle.setStyleSheet("padding:8px 0; border-radius:0; border:0; background:#2b3035; color:#cbd9bd; font-size:18px;")
        body_layout.addWidget(self.metadata_toggle)
        v.addWidget(self.body, 1)
        self.metadata.setVisible(self.settings.get("metadata_open", True))
        self.metadata_toggle.setText("▸" if self.settings.get("metadata_open", True) else "◂")

        actions = QHBoxLayout()
        self.selected_label = QLabel("Nenhuma foto selecionada")
        self.selected_label.setMinimumWidth(170)
        actions.addWidget(self.selected_label)
        self.flag_buttons = {}
        for text, flag, tip in [("✓  Picked", "picked", "C"), ("×  Rejeitar", "rejected", "X"), ("—", "none", "U · Limpar bandeira")]:
            b = self.button(text, lambda _, f=flag: self.annotate("flag", f), tip, True)
            self.flag_buttons[flag] = b
            actions.addWidget(b)
        actions.addSpacing(10)
        self.rating_buttons = []
        for i in range(1, 6):
            b = self.button("☆", lambda _, n=i: self.annotate("rating", n), f"{i} estrela(s) · {i}")
            b.setFixedWidth(32)
            b.setStyleSheet("padding:6px 0; font-size:19px; border:0;")
            self.rating_buttons.append(b)
            actions.addWidget(b)
        actions.addWidget(self.button("0", lambda: self.annotate("rating", 0), "Remover estrelas · 0"))
        actions.addSpacing(10)
        for color, value in COLORS.items():
            b = self.button("●", lambda _, c=color: self.annotate("color", c), COLOR_NAMES[color])
            b.setFixedWidth(29)
            b.setStyleSheet(f"color:{value}; font-size:21px; padding:2px; border:0;")
            actions.addWidget(b)
        actions.addWidget(self.button("∅", lambda: self.annotate("color", "none"), "Remover cor · Shift+0"))
        actions.addStretch()
        self.files_button = self.button("Organizar fotos ▾", self.files_menu, "Remover, excluir, mover ou copiar selecionadas")
        actions.addWidget(self.files_button)
        self.actions_frame = self.frame("actions", actions)
        v.addWidget(self.actions_frame)

        self.strip = self.make_view("strip")
        self.strip.setFixedHeight(129)
        v.addWidget(self.strip)
        self.status = QLabel("  X rejeita   ·   C escolhe   ·   1–5 estrelas   ·   Ctrl/Shift seleciona várias   ·   Botão direito organiza")
        self.status.setObjectName("muted")
        self.status.setContentsMargins(12, 7, 12, 7)
        v.addWidget(self.status)
        self.overlay = self.button("⛶  Sair da tela cheia  ·  Esc", self.fullscreen)
        self.overlay.setParent(root)
        self.overlay.setStyleSheet("background:rgba(40,44,50,235); color:#fff; padding:12px 17px; border:1px solid #87917f; border-radius:8px;")
        self.overlay.adjustSize()
        self.overlay.hide()

    def make_view(self, mode):
        view = QListView()
        view.setModel(self.model)
        delegate = PhotoDelegate(self.images, mode, view)
        view.setItemDelegate(delegate)
        view.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        view.setUniformItemSizes(True)
        view.setResizeMode(QListView.ResizeMode.Adjust)
        view.setLayoutMode(QListView.LayoutMode.Batched)
        view.setBatchSize(80)
        view.setMovement(QListView.Movement.Static)
        view.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        view.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        if mode == "grid":
            view.setViewMode(QListView.ViewMode.IconMode)
            view.setWrapping(True)
        elif mode == "strip":
            view.setFlow(QListView.Flow.LeftToRight)
            view.setWrapping(False)
            view.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        else:
            view.setViewMode(QListView.ViewMode.ListMode)
        if hasattr(self, "selection"):
            view.setSelectionModel(self.selection)
        else:
            self.selection = view.selectionModel()
            self.selection.selectionChanged.connect(self.selection_changed)
            self.selection.currentChanged.connect(self.current_changed)
        view.doubleClicked.connect(lambda _: self.set_mode("single"))
        view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        view.customContextMenuRequested.connect(lambda p, w=view: self.view_context(w, p))
        return view

    def shortcuts(self):
        self.bindings = []
        mapping = {"Ctrl+O": self.choose_folder, "F": self.fullscreen, "Escape": self.escape,
            "I": self.toggle_metadata,
            "B": self.background, "G": lambda: self.set_mode("grid"),
            "L": lambda: self.set_mode("list"), "E": lambda: self.set_mode("single"),
            "X": lambda: self.annotate("flag", "rejected"), "C": lambda: self.annotate("flag", "picked"),
            "U": lambda: self.annotate("flag", "none"), "0": lambda: self.annotate("rating", 0),
            "Shift+0": lambda: self.annotate("color", "none"), "Shift+9": lambda: self.annotate("color", "purple"),
            "Delete": self.delete_dialog, "Ctrl+A": self.select_all, "Ctrl+D": self.deselect,
            "Right": lambda: self.navigate(1), "Left": lambda: self.navigate(-1),
            "Ctrl+Shift+M": lambda: self.transfer(True), "Ctrl+Shift+C": lambda: self.transfer(False),
            "F1": self.help}
        for i in range(1, 6):
            mapping[str(i)] = lambda n=i: self.annotate("rating", n)
        for key, color in zip("6789", COLORS):
            mapping[key] = lambda c=color: self.annotate("color", c)
        for key, fn in mapping.items():
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.activated.connect(lambda f=fn: self.safe_shortcut(f))
            self.bindings.append(shortcut)

    def safe_shortcut(self, fn):
        focus = QApplication.focusWidget()
        editing = isinstance(focus, QLineEdit) or (isinstance(focus, QComboBox) and focus.isEditable())
        if not self.busy and not editing:
            fn()

    def choose_folder(self):
        if self.busy:
            return
        folder = QFileDialog.getExistingDirectory(self, "Escolher pasta de fotos", self.folder or self.settings.get("last_folder", ""))
        if folder:
            self.load_folder(folder)

    def load_folder(self, folder):
        self.scan_token += 1
        token = self.scan_token
        self.folder = str(Path(folder).absolute())
        self.folder_label.setText(Path(self.folder).name)
        self.folder_label.setToolTip(self.folder)
        self.folder_label.setMaximumWidth(280)
        self.setWindowTitle(f"Easy Photo Picker — {Path(self.folder).name}")
        self.empty_text.setText("Lendo a pasta…")
        # No old-folder selection may remain actionable during a new scan.
        self.photos = []
        self.model.reset([])
        self.update_info()
        self.stack.setCurrentWidget(self.empty)
        self.status.setText("  Procurando fotos…")
        scan_path = self.folder
        job = Job(lambda: scan_folder(scan_path))
        self.jobs.append(job)
        def done(result):
            self.jobs.remove(job)
            if token != self.scan_token:
                return
            if isinstance(result, Exception):
                self.status.setText("  Não foi possível abrir a pasta")
                QMessageBox.warning(self, "Pasta indisponível", str(result))
                return
            self.photos = [self.store.load(p) for p in result if not self.store.is_hidden(p)]
            self.settings["last_folder"] = self.folder
            self.save_settings()
            self.apply_filters()
            self.grid.setFocus()
        job.signals.done.connect(done)
        self.images.pool.start(job, 10)

    def save_settings(self):
        try:
            temp = self.settings_path.with_suffix(".tmp")
            temp.write_text(json.dumps(self.settings, ensure_ascii=False), encoding="utf-8")
            temp.replace(self.settings_path)
        except OSError:
            pass

    def selected(self):
        return [self.model.photos[i.row()] for i in sorted(self.selection.selectedIndexes(), key=lambda x: x.row())]

    def current_photo(self):
        index = self.selection.currentIndex()
        if index.isValid() and index.row() < len(self.model.photos):
            return self.model.photos[index.row()]
        return None

    def apply_filters(self, *_):
        if not hasattr(self, "filter_colors"):
            return
        selected_paths = {p.path for p in self.selected()}
        current = self.current_photo()
        old_row = max(0, self.selection.currentIndex().row())
        filtered = [p for p in self.photos if matches(p, self.flag_filter.currentData(),
            self.star_filter.currentData(), self.star_rule.currentIndex() == 0, self.filter_colors)
            and self.search.text().casefold() in Path(p.path).name.casefold()]
        self.syncing = True
        self.model.reset(filtered)
        current_row = None
        from PySide6.QtCore import QItemSelection, QItemSelectionModel
        chosen = QItemSelection()
        for row, photo in enumerate(filtered):
            idx = self.model.index(row)
            if photo.path in selected_paths:
                chosen.select(idx, idx)
            if current and photo.path == current.path:
                current_row = row
        if filtered:
            if current_row is None:
                current_row = min(old_row, len(filtered)-1)
            idx = self.model.index(current_row)
            if chosen.isEmpty():
                chosen.select(idx, idx)
            elif not chosen.contains(idx):
                idx = chosen.indexes()[0]
            self.selection.select(chosen, QItemSelectionModel.SelectionFlag.ClearAndSelect)
            self.selection.setCurrentIndex(idx, QItemSelectionModel.SelectionFlag.NoUpdate)
        self.syncing = False
        if filtered:
            self.stack.setCurrentIndex({"grid": 0, "list": 1, "single": 2}[self.mode])
        else:
            self.empty_text.setText("Nenhuma foto neste filtro. Limpe os filtros para ver mais." if self.photos else
                "Esta pasta não tem fotos disponíveis.\nUse ••• para restaurar fotos removidas do aplicativo.")
            self.stack.setCurrentWidget(self.empty)
        self.update_info()

    def update_info(self):
        selected = self.selected()
        current_index = self.selection.currentIndex()
        if selected and not self.selection.isSelected(current_index):
            from PySide6.QtCore import QItemSelectionModel
            self.selection.setCurrentIndex(self.selection.selectedIndexes()[0], QItemSelectionModel.SelectionFlag.NoUpdate)
        photo = self.current_photo()
        if not selected:
            photo = None
        self.selected_label.setText(f"{len(selected)} selecionada(s)  /  {len(self.model.photos)}")
        self.viewer.photo = photo
        self.viewer.update()
        self.metadata.set_photo(photo.path if photo else None)
        for flag, b in self.flag_buttons.items():
            b.setChecked(bool(selected) and all(p.flag == flag for p in selected))
        for i, b in enumerate(self.rating_buttons, 1):
            b.setText("★" if selected and all(p.rating >= i for p in selected) else "☆")
        self.files_button.setEnabled(bool(selected))
        picked = sum(p.flag == "picked" for p in self.photos)
        rejected = sum(p.flag == "rejected" for p in self.photos)
        self.status.setText(f"  {len(self.model.photos)} de {len(self.photos)} fotos    ·    {picked} picked    ·    {rejected} rejeitadas    ·    Marcações salvas automaticamente    |    Ctrl+A seleciona o filtro atual")

    def selection_changed(self, *_):
        if not self.syncing:
            self.update_info()

    def current_changed(self, current, previous):
        if self.syncing:
            return
        self.update_info()
        if current.isValid():
            self.strip.scrollTo(current)

    def annotate(self, field, value):
        if self.busy:
            return
        targets = self.selected()
        try:
            for photo in targets:
                updated = replace(photo, **{field: value})
                self.store.save(updated)
                setattr(photo, field, value)
        except Exception as exc:
            QMessageBox.warning(self, "Falha ao salvar marcação", str(exc))
        self.apply_filters()

    def set_mode(self, mode):
        self.mode = mode
        for b in self.views.buttons():
            b.setChecked(b.property("mode") == mode)
        if self.model.photos:
            self.stack.setCurrentIndex({"grid": 0, "list": 1, "single": 2}[mode])
            if mode != "single":
                view = self.grid if mode == "grid" else self.list_view
                view.scrollTo(self.selection.currentIndex())
                view.setFocus()
            else:
                self.viewer.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
                self.viewer.setFocus()
        self.viewer.update()

    def thumbnail_size(self, value):
        self.grid.itemDelegate().width = value
        self.grid.doItemsLayout()

    def image_ready(self, path, size):
        if size == 480:
            self.grid.viewport().update()
            self.list_view.viewport().update()
            self.strip.viewport().update()
        if self.viewer.photo and self.viewer.photo.path == path:
            self.viewer.update()

    def clear_filters(self):
        self.flag_filter.setCurrentIndex(0)
        self.star_filter.setCurrentIndex(0)
        self.star_rule.setCurrentIndex(0)
        self.filter_colors.clear()
        self.color_filter.setText("Cores ▾")
        self.search.clear()
        self.apply_filters()

    def color_menu(self):
        menu = QMenu(self)
        for color, name in COLOR_NAMES.items():
            action = menu.addAction(("●  " if color != "none" else "○  ") + name)
            action.setCheckable(True)
            action.setChecked(color in self.filter_colors)
            if color != "none":
                pix = QPixmap(14, 14)
                pix.fill(QColor(COLORS[color]))
                action.setIcon(QIcon(pix))
            action.triggered.connect(lambda checked, c=color: self.toggle_filter_color(c, checked))
        menu.exec(self.color_filter.mapToGlobal(QPoint(0, self.color_filter.height())))

    def toggle_filter_color(self, color, checked):
        if checked:
            self.filter_colors.add(color)
        else:
            self.filter_colors.discard(color)
        self.color_filter.setText(f"Cores ({len(self.filter_colors)}) ▾" if self.filter_colors else "Cores ▾")
        self.apply_filters()

    def background(self):
        names = ("black", "gray", "white")
        self.viewer.background_name = names[(names.index(self.viewer.background_name)+1) % len(names)]
        self.settings["background"] = self.viewer.background_name
        self.save_settings()
        self.viewer.update()

    def toggle_metadata(self):
        opened = self.metadata.isHidden()
        self.metadata.setVisible(opened)
        self.metadata_toggle.setText("▸" if opened else "◂")
        self.settings["metadata_open"] = opened
        self.save_settings()

    def fullscreen(self):
        if self.isFullScreen():
            self.showMaximized() if self.was_maximized else self.showNormal()
            self.header_frame.show()
            self.filter_frame.show()
            self.actions_frame.show()
            self.strip.show()
            self.status.show()
            self.overlay.hide()
        else:
            self.was_maximized = self.isMaximized()
            self.showFullScreen()
            self.header_frame.hide()
            self.filter_frame.hide()
            self.actions_frame.hide()
            self.strip.hide()
            self.status.hide()
            self.reveal_overlay()

    def escape(self):
        if self.isFullScreen():
            self.fullscreen()

    def reveal_overlay(self):
        self.overlay.adjustSize()
        self.overlay.move(self.centralWidget().width()-self.overlay.width()-22,
                          self.centralWidget().height()-self.overlay.height()-22)
        self.overlay.show()
        self.overlay.raise_()
        self.fade.start(2200)

    def hide_overlay(self):
        if self.overlay.underMouse():
            self.fade.start(1500)
        else:
            self.overlay.hide()

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.MouseMove and self.isFullScreen():
            self.reveal_overlay()
        return super().eventFilter(obj, event)

    def showEvent(self, event):
        super().showEvent(event)
        for child in self.findChildren(QWidget):
            child.setMouseTracking(True)
        self.setMouseTracking(True)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "overlay") and self.isFullScreen():
            self.reveal_overlay()

    def navigate(self, delta):
        from PySide6.QtCore import QItemSelectionModel
        if not self.model.photos:
            return
        row = max(0, min(len(self.model.photos)-1, self.selection.currentIndex().row()+delta))
        idx = self.model.index(row)
        self.selection.setCurrentIndex(idx, QItemSelectionModel.SelectionFlag.ClearAndSelect)
        self.grid.scrollTo(idx)
        self.list_view.scrollTo(idx)

    def select_all(self):
        self.grid.selectAll()

    def deselect(self):
        self.selection.clearSelection()

    def view_context(self, view, point):
        from PySide6.QtCore import QItemSelectionModel
        idx = view.indexAt(point)
        if idx.isValid() and not self.selection.isSelected(idx):
            self.selection.setCurrentIndex(idx, QItemSelectionModel.SelectionFlag.ClearAndSelect)
        self.context_menu(view.viewport().mapToGlobal(point))

    def context_menu(self, point):
        if not self.selected() or self.busy:
            return
        menu = self.organize_menu()
        menu.exec(point)

    def organize_menu(self):
        menu = QMenu(self)
        title = menu.addAction(f"{len(self.selected())} foto(s) selecionada(s)")
        title.setEnabled(False)
        menu.addSeparator()
        menu.addAction("✓  Marcar como picked   ·   C", lambda: self.annotate("flag", "picked"))
        menu.addAction("×  Marcar como rejeitada   ·   X", lambda: self.annotate("flag", "rejected"))
        menu.addAction("Limpar bandeira   ·   U", lambda: self.annotate("flag", "none"))
        stars = menu.addMenu("Estrelas")
        for i in range(6):
            stars.addAction("Sem estrelas" if i == 0 else "★"*i, lambda n=i: self.annotate("rating", n))
        colors = menu.addMenu("Etiqueta de cor")
        for color, name in COLOR_NAMES.items():
            colors.addAction(name, lambda c=color: self.annotate("color", c))
        menu.addSeparator()
        menu.addAction("Mover selecionadas para outra pasta…", lambda: self.transfer(True))
        menu.addAction("Copiar selecionadas para outra pasta…", lambda: self.transfer(False))
        menu.addSeparator()
        menu.addAction("Remover apenas do aplicativo", self.remove_from_app)
        menu.addAction("Excluir do disco (Lixeira)…", self.trash_selected)
        return menu

    def files_menu(self):
        if self.selected():
            self.organize_menu().exec(self.files_button.mapToGlobal(QPoint(0, self.files_button.height())))

    def remove_from_app(self):
        targets = self.selected()
        if not targets or self.busy:
            return
        removed = set()
        try:
            for photo in targets:
                self.store.set_hidden(photo.path, True)
                removed.add(photo.path)
        except Exception as exc:
            QMessageBox.warning(self, "Falha ao remover do aplicativo", str(exc))
        self.photos = [p for p in self.photos if p.path not in removed]
        self.apply_filters()
        self.status.setText(f"  {len(removed)} foto(s) removida(s) do aplicativo. Arquivos preservados. Use ••• para restaurar.")

    def delete_dialog(self):
        if not self.selected():
            return
        box = QMessageBox(self)
        box.setWindowTitle("O que fazer com as fotos?")
        box.setText(f"Você selecionou {len(self.selected())} foto(s).")
        box.setInformativeText("Remover do aplicativo mantém os arquivos na pasta. Excluir do disco envia os arquivos para a Lixeira do Windows.")
        remove = box.addButton("Só do aplicativo", QMessageBox.ButtonRole.ActionRole)
        trash = box.addButton("Excluir do disco…", QMessageBox.ButtonRole.DestructiveRole)
        cancel = box.addButton("Cancelar", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel)
        box.exec()
        if box.clickedButton() == remove:
            self.remove_from_app()
        elif box.clickedButton() == trash:
            self.trash_selected()

    def trash_selected(self):
        targets = self.selected()
        if not targets or self.busy:
            return
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Excluir arquivos do disco")
        box.setText(f"Enviar {len(targets)} foto(s) para a Lixeira?")
        box.setInformativeText("Os arquivos serão retirados da pasta original e do aplicativo.\nSe a Lixeira não estiver disponível, a operação falhará sem usar exclusão permanente.")
        box.setDetailedText("\n".join(p.path for p in targets))
        yes = box.addButton("Enviar para a Lixeira", QMessageBox.ButtonRole.DestructiveRole)
        cancel = box.addButton("Cancelar", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel)
        box.exec()
        if box.clickedButton() != yes:
            return
        from fileops import send_to_trash
        self.run_file_operation(targets, lambda photo: send_to_trash(photo.path), "Enviando para a Lixeira", remove=True)

    def transfer(self, move):
        targets = self.selected()
        if not targets or self.busy:
            return
        destination = QFileDialog.getExistingDirectory(self, "Mover para pasta" if move else "Copiar para pasta", self.folder)
        if not destination:
            return
        verb = "Mover" if move else "Copiar"
        box = QMessageBox(self)
        box.setWindowTitle(f"{verb} fotos selecionadas")
        box.setText(f"{verb} {len(targets)} foto(s) para:\n{destination}")
        box.setInformativeText(("Os arquivos sairão da pasta de origem." if move else "Os arquivos de origem serão preservados.") +
                               "\nArquivos com nomes já existentes serão ignorados, sem sobrescrever.")
        box.setDetailedText("\n".join(p.path for p in targets))
        yes = box.addButton(verb, QMessageBox.ButtonRole.AcceptRole)
        cancel = box.addButton("Cancelar", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel)
        box.exec()
        if box.clickedButton() != yes:
            return
        self.run_file_operation(targets, destination, "Movendo fotos" if move else "Copiando fotos", remove=move, transfer=True)

    def run_file_operation(self, targets, operation, title, remove=False, transfer=False):
        # A separate Store belongs to the worker thread; never share SQLite connections.
        data_dir = self.settings_path.parent
        self.busy = True
        self.centralWidget().setEnabled(False)
        progress = QProgressDialog(title + "…", "Parar após o arquivo atual", 0, len(targets), self)
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setMinimumDuration(0)
        progress.setAutoClose(False)
        progress.setValue(0)
        import threading
        cancelled = threading.Event()
        progress.canceled.connect(cancelled.set)
        class Progress(QObject):
            update = Signal(int)
        report = Progress(self)
        report.update.connect(progress.setValue)
        def work():
            successes, errors = [], []
            store = Store(data_dir)
            try:
                for i, photo in enumerate(targets):
                    if cancelled.is_set():
                        break
                    try:
                        if transfer:
                            from fileops import transfer_photo
                            transfer_photo(photo, operation, remove, store)
                        else:
                            operation(photo)
                        successes.append(photo.path)
                    except Exception as exc:
                        errors.append(f"{Path(photo.path).name}: {exc}")
                    report.update.emit(i+1)
            finally:
                store.close()
            return successes, errors
        job = Job(work)
        self.jobs.append(job)
        def finished(result):
            self.jobs.remove(job)
            progress.canceled.disconnect()
            progress.close()
            report.deleteLater()
            self.busy = False
            self.centralWidget().setEnabled(True)
            if isinstance(result, Exception):
                QMessageBox.warning(self, title, str(result))
                self.load_folder(self.folder)
                return
            successes, errors = result
            if remove:
                done = set(successes)
                self.photos = [p for p in self.photos if p.path not in done]
                self.apply_filters()
            self.status.setText(f"  {title}: {len(successes)} concluída(s), {len(errors)} falha(s)." + (" Operação interrompida." if cancelled.is_set() else ""))
            if errors:
                box = QMessageBox(self)
                box.setWindowTitle("Alguns arquivos não foram processados")
                box.setText(f"{len(successes)} concluído(s). {len(errors)} arquivo(s) não processado(s).")
                box.setInformativeText("Consulte os detalhes. Arquivos existentes no destino não foram sobrescritos.")
                box.setDetailedText("\n".join(errors))
                box.exec()
        job.signals.done.connect(finished)
        self.images.large_pool.start(job, 20)

    def more_menu(self):
        menu = QMenu(self)
        menu.addAction("Restaurar fotos removidas deste aplicativo", self.restore_hidden)
        menu.addAction("Recarregar pasta", lambda: self.load_folder(self.folder) if self.folder else None)
        menu.exec(self.more_button.mapToGlobal(QPoint(0, self.more_button.height())))

    def restore_hidden(self):
        if not self.folder:
            return
        try:
            for path in scan_folder(self.folder):
                self.store.set_hidden(path, False)
            self.load_folder(self.folder)
        except Exception as exc:
            QMessageBox.warning(self, "Não foi possível restaurar", str(exc))

    def help(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Easy Photo Picker · Guia rápido")
        dialog.resize(620, 600)
        layout = QVBoxLayout(dialog)
        text = QTextBrowser()
        text.setHtml("""<h2>Escolha. Organize. Comece a editar.</h2>
        <p>Abra uma pasta e clique nas miniaturas. <b>Ctrl+clique</b> seleciona várias;
        <b>Shift+clique</b> seleciona um intervalo; <b>Ctrl+A</b> seleciona todas as fotos do filtro atual.</p>
        <h3>Marcar as selecionadas</h3><p><b>C</b> picked · <b>X</b> rejeitada · <b>U</b> sem bandeira<br>
        <b>1–5</b> estrelas · <b>0</b> limpar estrelas<br>
        <b>6</b> vermelho · <b>7</b> amarelo · <b>8</b> verde · <b>9</b> azul<br>
        <b>Shift+9</b> roxo · <b>Shift+0</b> limpar cor</p>
        <h3>Ver</h3><p><b>G</b> grade · <b>L</b> lista · <b>E</b> individual · duplo clique abre individual<br>
        <b>← →</b> navegar · <b>F</b> tela cheia · <b>Esc</b> sair · <b>B</b> fundo preto/cinza/branco<br>
        <b>I</b> abre/fecha o painel direito de metadados; a setinha na borda direita faz a mesma coisa.<br>
        Em tela cheia, mova o mouse para revelar o botão no canto inferior direito.</p>
        <h3>Finalizar a seleção</h3><p>Use o <b>botão direito</b> ou <b>Organizar fotos</b>.<br>
        <b>Remover apenas do aplicativo:</b> preserva o arquivo no disco; restaure pelo menu •••.<br>
        <b>Excluir do disco:</b> pede confirmação e envia à Lixeira. Sem exclusão permanente alternativa.<br>
        <b>Mover:</b> leva os arquivos à pasta de edição. <b>Copiar:</b> preserva os originais.<br>
        Nomes existentes no destino nunca são sobrescritos. A janela de escolher pasta permite criar uma nova pasta.</p>
        <p>Filtre por picked, estrelas ou cor e use Ctrl+A para organizar todo o resultado.
        As marcações são salvas automaticamente no computador. RAW usa a prévia embutida quando disponível,
        identificada no modo individual. O suporte depende do formato e da câmera.
        O fundo preto/branco não é prova de impressão ICC. Fotos não são enviadas à internet.</p>""")
        layout.addWidget(text)
        layout.addWidget(self.button("Entendi", dialog.accept))
        dialog.exec()

    def closeEvent(self, event):
        if self.busy:
            QMessageBox.information(self, "Operação em andamento", "Aguarde a operação ou use Parar antes de fechar.")
            event.ignore()
            return
        self.scan_token += 1
        self.metadata.shutdown()
        self.images.pool.clear()
        self.images.large_pool.clear()
        self.images.pool.waitForDone()
        self.images.large_pool.waitForDone()
        self.store.close()
        super().closeEvent(event)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", nargs="?")
    parser.add_argument("--data-dir", type=Path, default=DATA)
    args = parser.parse_args()
    app = QApplication(sys.argv[:1])
    app.setApplicationName("Easy Photo Picker")
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    def unexpected_error(exc_type, exc, tb):
        import traceback
        args.data_dir.mkdir(parents=True, exist_ok=True)
        message = "".join(traceback.format_exception(exc_type, exc, tb))
        with (args.data_dir / "errors.log").open("a", encoding="utf-8") as log:
            log.write(message + "\n")
        QMessageBox.critical(None, "Easy Photo Picker", "Ocorreu um erro.\n" + str(exc) + "\n\nDetalhes registrados em errors.log na pasta de dados do aplicativo.")
    sys.excepthook = unexpected_error
    window = MainWindow(args.data_dir)
    window.show()
    if args.folder:
        window.load_folder(args.folder)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
