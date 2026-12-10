"""Read-only, asynchronous metadata inspector for the active photo."""
from collections import OrderedDict
from pathlib import Path

from PySide6.QtCore import Qt, QObject, Signal, QRunnable, QThreadPool, QTimer
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QLabel, QLineEdit, QTabWidget,
                             QTableWidget, QTableWidgetItem, QHeaderView, QAbstractItemView)

from metadata_reader import read_metadata

CATEGORIES = ("Resumo", "Arquivo", "Câmera", "Exposição", "Lente", "GPS", "IPTC/XMP", "Todos")


class Result(QObject):
    done = Signal(object)


class ReadTask(QRunnable):
    def __init__(self, path):
        super().__init__()
        self.path = path
        self.signals = Result()

    def run(self):
        try:
            result = read_metadata(self.path)
        except Exception as exc:
            result = {"Resumo": [("Não foi possível ler", str(exc))]}
        self.signals.done.emit(result)


class MetadataPanel(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("metadataPanel")
        self.setMinimumWidth(300)
        self.setMaximumWidth(700)
        self.path = None
        self.key = None
        self.cache = OrderedDict()
        self.jobs = {}
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(2)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.load)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 8)
        layout.setSpacing(10)
        title = QLabel("METADADOS")
        title.setStyleSheet("font-size:13px; font-weight:600; color:#d5dfcc;")
        layout.addWidget(title)
        self.filename = QLabel("Selecione uma foto")
        self.filename.setWordWrap(True)
        self.filename.setTextFormat(Qt.TextFormat.PlainText)
        self.filename.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.filename)
        self.status = QLabel("Os dados da foto ativa aparecem aqui.")
        self.status.setWordWrap(True)
        self.status.setStyleSheet("color:#9fa6b1; font-size:11px;")
        layout.addWidget(self.status)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Buscar metadado ou valor…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.filter_rows)
        layout.addWidget(self.search)
        self.tabs = QTabWidget()
        self.tabs.setUsesScrollButtons(True)
        self.tabs.setDocumentMode(True)
        self.tabs.setStyleSheet("QTabBar QToolButton {padding:0; border-radius:0; width:20px; color:#eeeeee;} QTabBar::scroller {width:40px;}")
        self.tables = {}
        for name in CATEGORIES:
            table = QTableWidget(0, 2)
            table.setHorizontalHeaderLabels(["Campo", "Valor"])
            table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
            table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
            table.setWordWrap(True)
            table.setAlternatingRowColors(True)
            table.verticalHeader().hide()
            table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
            table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
            table.setColumnWidth(0, 140)
            table.setStyleSheet("QTableWidget {border:0; background:#22252a; alternate-background-color:#282c32; gridline-color:#363c44;} QHeaderView::section {background:#30353b; color:#afb7c3; padding:6px; border:0;}")
            self.tables[name] = table
            self.tabs.addTab(table, name)
        self.tabs.currentChanged.connect(self.fit_rows)
        layout.addWidget(self.tabs, 1)
        note = QLabel("Somente leitura · Dados presentes no arquivo")
        note.setStyleSheet("color:#8c949f; font-size:10px;")
        layout.addWidget(note)

    def set_photo(self, path):
        try:
            stat = Path(path).stat() if path else None
            key = (path, stat.st_size, stat.st_mtime_ns) if stat else None
        except OSError:
            key = (path, None, None)
        if key == self.key:
            return
        self.path, self.key = path, key
        self.timer.stop()
        self.filename.setText(Path(path).name if path else "Selecione uma foto")
        self.filename.setToolTip(path or "")
        for table in self.tables.values():
            table.setRowCount(0)
        self.status.setText("Carregando metadados…" if path else "Nenhuma foto selecionada.")
        if path and self.isVisible():
            self.timer.start(140)

    def showEvent(self, event):
        super().showEvent(event)
        if self.path:
            self.timer.start(0)

    def load(self):
        if not self.path or not self.isVisible():
            return
        key = self.key
        if key in self.cache:
            self.cache.move_to_end(key)
            self.display(self.cache[key])
            return
        if key in self.jobs:
            return
        task = ReadTask(self.path)
        self.jobs[key] = task
        task.signals.done.connect(lambda result, k=key: self.loaded(k, result))
        self.pool.start(task)

    def loaded(self, key, result):
        self.jobs.pop(key, None)
        self.cache[key] = result
        while len(self.cache) > 64:
            self.cache.popitem(last=False)
        # Rapid navigation must never show the previous file's metadata.
        if key == self.key:
            self.display(result)

    def display(self, metadata):
        total = len(metadata.get("Todos", []))
        self.status.setText(f"{total} campos disponíveis · foto ativa" if total else "Confira as informações de leitura na aba Resumo.")
        for name, table in self.tables.items():
            rows = metadata.get(name, [])
            if not rows:
                rows = [("Sem dados", "Não informado neste arquivo.")]
            table.setRowCount(len(rows))
            for row, (field, value) in enumerate(rows):
                for col, text in enumerate((field, value)):
                    item = QTableWidgetItem(str(text))
                    item.setToolTip(str(text))
                    table.setItem(row, col, item)
        self.filter_rows()

    def filter_rows(self, *_):
        query = self.search.text().casefold()
        for table in self.tables.values():
            for row in range(table.rowCount()):
                values = " ".join(table.item(row, col).text() for col in range(2) if table.item(row, col))
                table.setRowHidden(row, query not in values.casefold())
        self.fit_rows()

    def fit_rows(self, *_):
        table = self.tabs.currentWidget()
        if table:
            table.resizeRowsToContents()

    def shutdown(self):
        self.timer.stop()
        self.pool.clear()
        self.pool.waitForDone()
