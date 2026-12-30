"""Native offline media index."""
import json
import subprocess
import os
import sqlite3
import sys
import time
from pathlib import Path
from threading import Event

from PySide6.QtCore import (
    QDateTime, QLocale, QProcess, QProcessEnvironment, QSettings, QSize, Qt, QThread, QThreadPool, QTimer,
    QUrl, Signal,
)
from PySide6.QtGui import QAction, QDesktopServices, QIcon, QColor, QPixmap
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFrame, QHBoxLayout, QHeaderView,
    QInputDialog, QLabel, QLineEdit, QMainWindow, QMenu, QMessageBox, QPlainTextEdit,
    QProgressBar, QPushButton, QSizePolicy, QSplitter, QStyle, QTreeWidget, QTreeWidgetItem,
    QVBoxLayout, QWidget,
)

import appearance
from catalog import Catalog, ScanCancelled, display_path
from system_tools import system_environment

DATA_ROOT = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
ROLE = Qt.ItemDataRole.UserRole
ALL = ("all", None)
LOOSE = ("loose", None)
APP_NAME = "Kantin's Catalogue"
PAGE = 200


def format_size(value):
    return QLocale().formattedDataSize(value) if value is not None else "—"


def button(label, action, icon=""):
    widget = QPushButton(label)
    widget.setCursor(Qt.CursorShape.PointingHandCursor)
    if icon:
        widget.setIcon(QIcon.fromTheme(icon))
    widget.clicked.connect(lambda: action())
    return widget


def label(text="", style=""):
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setStyleSheet(style)
    widget.setWordWrap(True)
    return widget


class MediaPicker(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Pilih media atau folder")
        self.resize(880, 510)
        self.root = None
        layout = QVBoxLayout(self)
        self.devices = QTreeWidget()
        self.devices.setRootIsDecorated(False)
        self.devices.setHeaderLabels(["Media", "Perangkat", "Format", "Kapasitas", "Titik kait"])
        for column, width in enumerate((155, 120, 85, 105)):
            self.devices.setColumnWidth(column, width)
        layout.addWidget(self.devices)
        self.note = label()
        layout.addWidget(self.note)
        actions = QHBoxLayout()
        actions.addWidget(button("Muat ulang", self.refresh, "view-refresh"))
        actions.addWidget(button("Pilih folder…", self.choose_folder, "folder-open"))
        actions.addStretch()
        actions.addWidget(button("Batal", self.reject))
        self.use = button("Pilih media", self.accept_media)
        self.use.setObjectName("primary")
        actions.addWidget(self.use)
        layout.addLayout(actions)
        self.devices.currentItemChanged.connect(self.update_selection)
        self.devices.itemActivated.connect(self.accept_media)
        self.refresh()

    def refresh(self):
        self.devices.clear()
        self.update_selection()
        try:
            output = subprocess.check_output(
                ["lsblk", "--json", "--list", "--bytes", "--output",
                 "NAME,TYPE,FSTYPE,LABEL,SIZE,MOUNTPOINTS"], timeout=5, text=True,
                env=system_environment(),
            )
            devices = json.loads(output)["blockdevices"]
        except (OSError, subprocess.SubprocessError, ValueError, KeyError) as error:
            self.note.setText(f"Daftar media gagal dimuat. Gunakan Pilih folder. ({error})")
            return
        for device in devices:
            kind = device["type"]
            fmt = device["fstype"] or ""
            if fmt == "swap" or kind == "loop":
                continue
            mounts = [m for m in device["mountpoints"] if m and m.startswith("/")]
            if not mounts and not fmt and kind not in ("part", "rom"):
                continue
            for mount in mounts or [None]:
                name = device["label"] or ("CD/DVD" if kind == "rom" else device["name"])
                size = QLocale().formattedDataSize(device["size"]) if fmt else "—"
                status = "Belum terpasang" if fmt else "Tidak ada sistem berkas"
                item = QTreeWidgetItem([name, device["name"], fmt, size, mount or status])
                item.setData(0, ROLE, mount)
                item.setToolTip(4, mount or status)
                item.setIcon(0, QIcon.fromTheme("media-optical" if kind == "rom" else "drive-harddisk"))
                self.devices.addTopLevelItem(item)

    def selected_root(self):
        item = self.devices.currentItem()
        return item.data(0, ROLE) if item else None

    def update_selection(self):
        root = self.selected_root()
        self.use.setEnabled(bool(root))
        if root:
            self.note.setText(f"Akar indeks: {root}")
        elif self.devices.currentItem():
            self.note.setText("Pasang media melalui Dolphin, lalu klik Muat ulang.")
        else:
            self.note.setText("Pilih partisi untuk mengindeks seluruh isinya atau pilih satu folder.")

    def accept_media(self):
        if self.selected_root():
            self.root = self.selected_root()
            self.accept()

    def choose_folder(self):
        path = QFileDialog.getExistingDirectory(
            self, "Pilih folder untuk diindeks", self.selected_root() or "/"
        )
        if path:
            self.root = path
            self.accept()


class Scanner(QThread):
    progress = Signal(int, int)

    def __init__(self, catalog, root, name, volume, category):
        super().__init__()
        self.catalog = catalog
        self.args = root, name, volume
        self.category = category
        self.cancel = Event()
        self.result = None
        self.error = None

    def run(self):
        try:
            self.result = self.catalog.scan(*self.args, self.cancel, self.progress.emit,
                                            category=self.category)
        except ScanCancelled:
            pass
        except Exception as error:
            self.error = str(error)


class FileJob(QThread):
    progress = Signal(int, int, int)

    def __init__(self, catalog, items, action, destination):
        super().__init__()
        self.catalog = catalog
        self.items = items
        self.action = action
        self.destination = destination
        self.errors = []

    def run(self):
        for index, (volume, path) in enumerate(self.items, 1):
            last = -1

            def report(fraction):
                nonlocal last
                percent = min(99, int(100 * fraction))
                if percent > last:
                    self.progress.emit(index, len(self.items), percent)
                    last = percent

            report(0)
            try:
                self.catalog.file_action(volume, path, self.action, self.destination, report)
            except Exception as error:
                reason = "Nama sudah ada di tujuan." if isinstance(error, FileExistsError) else str(error)
                self.errors.append(f'{volume["label"]} / {display_path(path)} — {reason}')
            self.progress.emit(index, len(self.items), 100)


class DatabaseJob(QThread):
    def __init__(self, catalog, filename, restoring):
        super().__init__()
        self.catalog = catalog
        self.filename = filename
        self.restoring = restoring
        self.error = None

    def run(self):
        try:
            operation = self.catalog.restore if self.restoring else self.catalog.backup
            operation(self.filename)
        except Exception as error:
            self.error = str(error)


def connected_media(volumes):
    output = subprocess.check_output(
        ["findmnt", "--json", "--list", "--output", "TARGET,SOURCE,UUID"],
        timeout=5, text=True, env=system_environment(),
    )
    mounts = {}
    for mount in json.loads(output)["filesystems"]:
        target = mount["target"]
        mounts[target] = json.dumps([target, mount["uuid"] or mount["source"]])
    online = set()
    for key, volume in volumes.items():
        root = volume["root"]
        if not root or not os.path.isabs(root):
            continue
        parent = root
        while parent not in mounts and parent != "/":
            parent = os.path.dirname(parent)
        if mounts.get(parent) == volume["signature"] and os.path.isdir(root):
            online.add(key)
    return online


class MediaSync(QThread):
    progress = Signal(str)

    def __init__(self, catalog, selected=None):
        super().__init__()
        self.catalog = catalog
        self.selected = selected
        self.cancel = Event()
        self.updated = 0
        self.offline = 0
        self.added = self.modified = self.removed = 0
        self.errors = []

    def run(self):
        try:
            volumes = {row["id"]: row for row in self.catalog.volumes()}
            online = connected_media(volumes)
            self.offline = len(volumes) - len(online)
            if self.selected is not None:
                online &= self.selected
            targets = [row for key, row in volumes.items() if key in online]
            for index, volume in enumerate(targets, 1):
                if self.cancel.is_set():
                    break
                title = f'{index}/{len(targets)} · {volume["label"]}'

                def report(added, modified, removed):
                    self.progress.emit(f"{title} · {added:,} baru · {modified:,} berubah · {removed:,} dihapus")

                report(0, 0, 0)
                try:
                    added, modified, removed = self.catalog.sync(volume, self.cancel, report)
                    self.added += added
                    self.modified += modified
                    self.removed += removed
                    self.updated += 1
                except ScanCancelled:
                    break
                except Exception as error:
                    self.errors.append(f'{volume["label"]}: {error}')
        except Exception as error:
            self.errors.append(str(error))


class Window(QMainWindow):
    availability_ready = Signal(object, object)

    def __init__(self, catalog):
        super().__init__()
        self.catalog = catalog
        self.worker = None
        self.file_job = None
        self.folder = b""
        self.page = 0
        self.database_job = None
        self.database_menu = self.menuBar().addMenu("Katalog")
        self.database_menu.addAction(QIcon.fromTheme("document-save-as"), "Backup database…", self.choose_backup)
        self.database_menu.addAction(QIcon.fromTheme("document-revert"), "Restore database…", self.choose_restore)
        self.setWindowTitle(APP_NAME)
        self.resize(1330, 800)
        if not QIcon.themeName():
            QIcon.setThemeSearchPaths(QIcon.themeSearchPaths() + ["/usr/share/icons"])
            QIcon.setThemeName("breeze")
        self.setWindowIcon(QIcon(appearance.disc(64)))
        self.setStyleSheet(appearance.style())
        split = QSplitter()
        split.setChildrenCollapsible(False)
        self.setCentralWidget(split)
        side = QWidget()
        side.setObjectName("sidebar")
        left = QVBoxLayout(side)
        left.setContentsMargins(16, 22, 16, 16)
        left.setSpacing(10)
        brand = QHBoxLayout()
        logo = QLabel()
        logo.setPixmap(appearance.disc(38))
        brand.addWidget(logo)
        brand.addWidget(label(APP_NAME, "font-size: 17px; font-weight: 700"), 1)
        left.addLayout(brand)
        left.addSpacing(12)
        self.add = button("Tambah media", self.add_media)
        self.add.setIcon(appearance.icon("list-add", "#0b3038"))
        self.add.setObjectName("primary")
        left.addWidget(self.add)
        self.sync = button("Sinkronkan media", self.sync_media)
        self.sync.setIcon(appearance.icon("view-refresh", "#91f5e6"))
        self.sync.setToolTip("Perbarui indeks semua media yang terhubung")
        left.addWidget(self.sync)
        self.settings = QSettings("Kantin", "Catalogue")
        self.retry_after = {}
        self.auto_sync = QCheckBox("Sinkronisasi otomatis")
        self.auto_sync.setStyleSheet("color: #d9e6f6; padding: 5px; spacing: 8px")
        self.auto_sync.setToolTip("Perbarui indeks saat media terhubung atau isinya berubah")
        self.auto_sync.setChecked(self.settings.value("autoSync", False, type=bool))
        self.auto_sync.toggled.connect(self.toggle_auto_sync)
        left.addWidget(self.auto_sync)
        left.addSpacing(8)
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setIconSize(QSize(19, 19))
        self.tree.setMouseTracking(True)
        self.tree.setIndentation(16)
        self.tree.setAccessibleName("Kategori dan media")
        self.tree.currentItemChanged.connect(self.select_scope)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self.context_menu)
        left.addWidget(self.tree, 1)
        self.create = button("Kategori baru", lambda: self.new_category(None), "folder-new")
        left.addWidget(self.create)
        self.sub = button("Subkategori", lambda: self.new_category(self.scope[1]), "folder-new")
        self.create.setIcon(appearance.icon("folder-new", "#91f5e6"))
        self.sub.setIcon(appearance.icon("go-next", "#91f5e6"))
        left.addWidget(self.sub)
        panel = QWidget()
        panel.setObjectName("workspace")
        main = QVBoxLayout(panel)
        main.setContentsMargins(24, 22, 24, 16)
        main.setSpacing(12)
        title = QHBoxLayout()
        self.heading = label(style="font-size: 27px; font-weight: 700")
        title.addWidget(self.heading, 1)
        self.move = button("Pindahkan", self.move_media, "folder-move")
        self.scan_again = button("Pindai ulang", self.rescan, "view-refresh")
        for control in (self.move, self.scan_again):
            title.addWidget(control)
        main.addLayout(title)
        self.stats = label()
        self.stats.setObjectName("secondary")
        main.addWidget(self.stats)
        metrics = QHBoxLayout()
        metrics.setSpacing(12)
        self.metrics = {}
        for key, title_text, color in (
            ("count", "Media", "#357ee8"),
            ("indexed_size", "Terindeks", "#9370e6"),
            ("capacity", "Kapasitas", "#e59728"),
            ("free_space", "Ruang kosong", "#15ae99"),
        ):
            metric = appearance.Metric(title_text, key, QColor(color))
            self.metrics[key] = metric.value
            metrics.addWidget(metric, 1)
        main.addLayout(metrics)
        filters = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Cari nama berkas atau folder di pilihan ini  ·  Ctrl+F")
        self.search.setClearButtonEnabled(True)
        self.search.addAction(QIcon.fromTheme("edit-find"), QLineEdit.ActionPosition.LeadingPosition)
        self.timer = QTimer(self, singleShot=True, interval=220)
        self.timer.timeout.connect(self.reset)
        self.search.textChanged.connect(lambda: self.timer.start())
        find = QAction(self)
        find.setShortcut("Ctrl+F")
        find.triggered.connect(self.search.setFocus)
        self.addAction(find)
        filters.addWidget(self.search, 1)
        self.kind = QComboBox()
        self.kind.addItem("Semua jenis")
        self.kind.addItem("Berkas", 0)
        self.kind.addItem("Folder", 1)
        self.kind.currentIndexChanged.connect(self.reset)
        filters.addWidget(self.kind)
        main.addLayout(filters)
        nav = QHBoxLayout()
        self.up = button("Naik", self.go_up, "go-up")
        nav.addWidget(self.up)
        self.path = label()
        self.path.setObjectName("path")
        self.path.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        nav.addWidget(self.path, 1)
        main.addLayout(nav)
        self.table = QTreeWidget()
        self.table.setRootIsDecorated(False)
        self.table.setItemDelegateForColumn(4, appearance.SpaceDelegate(self.table))
        self.table.setIconSize(QSize(22, 22))
        self.table.setMouseTracking(True)
        self.table.setUniformRowHeights(True)
        self.table.setAlternatingRowColors(True)
        self.table.setHeaderLabels(["Nama", "Media", "Folder", "Ukuran", "Diubah"])
        header = self.table.header()
        self.sort_columns = {0: "name", 3: "size", 4: "modified"}
        self.entry_sort = (None, False)
        self.catalog_columns = {0: "name", 2: "indexed_size", 3: "capacity", 4: "free_space",
                                5: "folders", 6: "files", 7: "scanned_at"}
        self.catalog_sort = (None, False)
        header.setSectionsClickable(True)
        header.sectionClicked.connect(self.sort_clicked)
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        header.setMinimumSectionSize(88)
        self.table.setColumnWidth(0, 196)
        self.table.setHorizontalScrollMode(QTreeWidget.ScrollMode.ScrollPerPixel)
        for i, width in enumerate([130, 160, 100, 148], 1):
            self.table.setColumnWidth(i, width)
        self.table.itemActivated.connect(self.open_item)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.file_menu)
        main.addWidget(self.table, 1)
        self.empty = label()
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.blank = QWidget()
        self.blank.setObjectName("empty")
        empty_layout = QVBoxLayout(self.blank)
        empty_layout.addStretch()
        empty_icon = QLabel()
        empty_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_icon.setPixmap(appearance.disc(76))
        empty_layout.addWidget(empty_icon)
        empty_layout.addSpacing(12)
        empty_layout.addWidget(self.empty)
        empty_layout.addStretch()
        main.addWidget(self.blank, 1)
        footer = QHBoxLayout()
        self.info = label()
        self.info.setObjectName("secondary")
        footer.addWidget(self.info, 1)
        self.copy = button("Salin lokasi", self.copy_location, "edit-copy")
        self.table.itemSelectionChanged.connect(self.selection_changed)
        self.previous = button("Sebelumnya", lambda: self.turn(-1), "go-previous")
        self.next = button("Berikutnya", lambda: self.turn(1), "go-next")
        for control in (self.copy, self.previous, self.next):
            footer.addWidget(control)
        main.addLayout(footer)
        split.addWidget(side)
        split.addWidget(panel)
        split.setSizes([268, 1062])
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        self.stop = button("Batalkan", lambda: self.worker.cancel.set())
        self.selection_status = QLabel()
        self.file_bar = QProgressBar()
        self.file_bar.setFixedWidth(240)
        self.file_bar.setAccessibleName("Progres operasi berkas")
        self.statusBar().addPermanentWidget(self.file_bar)
        self.file_bar.hide()
        self.statusBar().addPermanentWidget(self.selection_status)
        self.statusBar().addPermanentWidget(self.stop)
        self.stop.hide()
        self.online = set()
        self.checking_media = False
        self.availability_ready.connect(self.update_availability)
        self.media_timer = QTimer(self, interval=3000)
        self.media_timer.timeout.connect(self.check_media)
        self.media_timer.start()
        self.catalog.fill_missing_sizes()
        self.reload()

    def choose_backup(self):
        dialog = QFileDialog(self, "Simpan backup katalog")
        dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
        dialog.setNameFilter("Katalog SQLite (*.sqlite3)")
        dialog.setDefaultSuffix("sqlite3")
        stamp = QDateTime.currentDateTime().toString("yyyyMMdd-HHmmss")
        dialog.selectFile(f"catalog-{stamp}.sqlite3")
        if dialog.exec():
            self.start_database_job(dialog.selectedFiles()[0], False)

    def choose_restore(self):
        filename, _ = QFileDialog.getOpenFileName(
            self, "Pulihkan katalog", "", "Katalog SQLite (*.sqlite3 *.sqlite *.db);;Semua berkas (*)"
        )
        if not filename:
            return
        dialog = QMessageBox(self)
        dialog.setWindowTitle("Restore katalog")
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setText(f"Ganti seluruh katalog aktif dengan backup berikut?\n{filename}")
        dialog.setInformativeText(
            "Kategori, indeks, dan catatan saat ini akan diganti. Berkas asli di media tetap tersimpan."
        )
        restore = dialog.addButton("Pulihkan katalog", QMessageBox.ButtonRole.DestructiveRole)
        cancel = dialog.addButton("Batal", QMessageBox.ButtonRole.RejectRole)
        dialog.setDefaultButton(cancel)
        dialog.exec()
        if dialog.clickedButton() == restore:
            self.start_database_job(filename, True)

    def start_database_job(self, filename, restoring):
        self.timer.stop()
        self.centralWidget().setEnabled(False)
        self.database_menu.setEnabled(False)
        self.file_bar.setRange(0, 0)
        self.file_bar.show()
        self.statusBar().showMessage("Memulihkan katalog…" if restoring else "Membuat backup…")
        self.database_job = DatabaseJob(self.catalog, filename, restoring)
        self.database_job.finished.connect(self.database_finished)
        self.database_job.start()

    def database_finished(self):
        job, self.database_job = self.database_job, None
        job.deleteLater()
        self.file_bar.hide()
        self.centralWidget().setEnabled(True)
        self.database_menu.setEnabled(True)
        self.statusBar().clearMessage()
        if job.error:
            title = "Restore gagal" if job.restoring else "Backup gagal"
            QMessageBox.warning(self, title, job.error)
            return
        if job.restoring:
            self.clear_search()
            self.reload()
            self.statusBar().showMessage("Katalog berhasil dipulihkan.", 7000)
        else:
            self.statusBar().showMessage(f"Backup tersimpan di {job.filename}", 10000)

    def check_media(self):
        if self.checking_media or not self.volumes:
            return
        self.checking_media = True
        volumes = self.volumes

        def check():
            try:
                online = connected_media(volumes)
            except (OSError, subprocess.SubprocessError, ValueError, KeyError):
                online = None
            self.availability_ready.emit(volumes, online)

        QThreadPool.globalInstance().start(check)

    def update_availability(self, volumes, online):
        self.checking_media = False
        if volumes is not self.volumes:
            self.check_media()
            return
        if online is None:
            return
        for key in self.online - online:
            self.catalog.changes.pop(key, None)
            self.retry_after.pop(key, None)
        changed = self.online ^ online
        self.online = online
        for key in changed:
            self.set_media_icon(self.nodes["volume", key], key, True)
        if changed and not self.table.isColumnHidden(1):
            for index in range(self.table.topLevelItemCount()):
                row = self.table.topLevelItem(index)
                data = row.data(0, ROLE)
                if self.browsing_entries:
                    if data[0] in changed:
                        self.set_media_icon(row, data[0], False, 1)
                elif data[0] == "volume" and data[1] in changed:
                    self.set_media_icon(row, data[1], False)

        self.maybe_sync()

    def toggle_auto_sync(self, enabled):
        self.settings.setValue("autoSync", enabled)
        self.retry_after.clear()
        if enabled:
            self.check_media()

    def maybe_sync(self):
        if (not self.isVisible() or not self.auto_sync.isChecked() or self.worker or self.file_job or self.database_job
                or QApplication.activeModalWidget() or QApplication.activePopupWidget()):
            return
        now = time.monotonic()
        pending = set()
        for key in self.online:
            if now < self.retry_after.get(key, 0):
                continue
            log = self.catalog.changes.get(key)
            if log is None or log.has_changes():
                pending.add(key)
        if pending:
            self.sync_media(pending)

    def set_media_icon(self, item, key, sidebar, column=0):
        online = key in self.online
        status = "Terhubung" if online else "Offline"
        item.setIcon(column, appearance.media_icon(online, sidebar))
        item.setToolTip(column, f"{item.text(column)} · {status}")

    def reload(self, selected=ALL):
        expanded = {key for key, node in getattr(self, "nodes", {}).items() if node.isExpanded()}
        self.tree.blockSignals(True)
        self.tree.clear()
        self.nodes = {}
        self.groups = {}
        previous = getattr(self, "volumes", {})
        self.volumes = {v["id"]: v for v in self.catalog.volumes()}
        self.online = {key for key in self.online if key in self.volumes
                       and previous[key]["signature"] == self.volumes[key]["signature"]
                       and previous[key]["root"] == self.volumes[key]["root"]}

        def node(parent, scope, name, icon):
            item = QTreeWidgetItem(parent, [name])
            if scope[0] == "volume":
                self.set_media_icon(item, scope[1], True)
            else:
                item.setIcon(0, appearance.icon(icon, "#aecbff"))
                item.setToolTip(0, name)
            item.setData(0, ROLE, scope)
            self.nodes[scope] = item
            return item

        node(self.tree, ALL, "Semua media", "view-grid")
        children = {}
        for row in self.catalog.categories():
            children.setdefault(row["parent"], []).append(row)

        def branch(parent, identifier, prefix):
            for row in children.get(identifier, []):
                key = row["id"]
                item = node(parent, ("category", key), row["name"], "folder")
                self.groups[key] = prefix + row["name"]
                branch(item, key, self.groups[key] + "  ›  ")

        branch(self.tree, None, "")
        node(self.tree, LOOSE, "Tanpa kategori", "folder-grey")
        for key, media in self.volumes.items():
            parent = self.nodes.get(("category", media["category"]), self.nodes[LOOSE])
            node(parent, ("volume", key), media["label"], "drive-harddisk")
        for key in expanded:
            if key in self.nodes:
                self.nodes[key].setExpanded(True)
        target = self.nodes.get(selected, self.nodes[ALL])
        self.tree.setCurrentItem(target)
        target.setExpanded(True)
        self.tree.scrollToItem(target)
        self.tree.blockSignals(False)
        self.select_scope(target)
        self.check_media()

    def select_scope(self, item):
        if not item:
            return
        self.clear_search()
        self.scope = tuple(item.data(0, ROLE))
        group, key = self.scope
        self.media = self.volumes[key] if group == "volume" else None
        self.heading.setText(item.text(0))
        self.sub.setEnabled(group == "category" and not self.worker and not self.file_job)
        self.move.setVisible(bool(self.media))
        self.scan_again.setVisible(bool(self.media and self.media["root"]))
        totals = self.media_totals(item)
        self.category = key if group == "category" else self.media["category"] if self.media else None
        self.add.setToolTip("Tujuan: " + self.groups.get(self.category, "Tanpa kategori"))
        for field, value in self.metrics.items():
            value.setText(str(totals[field]) if field == "count" else format_size(totals[field]))
        summary = f'{totals["folders"]:,} folder   ·   {totals["files"]:,} berkas'
        if self.media:
            summary += "\n" + (self.media["root"] or self.media["source"])
        self.stats.setText(summary)
        self.folder = b""
        self.reset()

    def media_totals(self, item):
        group = item.data(0, ROLE)[0]
        volumes = list(self.volumes.values())
        if group != "all":
            volumes = []
            stack = [item]
            while stack:
                node = stack.pop()
                kind, identifier = node.data(0, ROLE)
                if kind == "volume":
                    volumes.append(self.volumes[identifier])
                stack.extend(node.child(i) for i in range(node.childCount()))
        totals = {"count": len(volumes),
                  "scanned_at": max((v["scanned_at"] for v in volumes), default=None)}
        for field in ("files", "folders", "capacity", "free_space", "indexed_size"):
            values = [volume[field] for volume in volumes]
            totals[field] = None if None in values else sum(values)
        return totals

    def turn(self, delta):
        self.page += delta
        self.refresh()

    def reset(self):
        self.page = 0
        self.refresh()

    def show_children(self, offset):
        parent = self.tree.currentItem()
        if self.scope == ALL:
            children = [self.nodes["volume", key] for key in self.volumes]
        else:
            children = [parent.child(i) for i in range(parent.childCount())]
        records = []
        for node in children:
            scope = tuple(node.data(0, ROLE))
            totals = self.volumes[scope[1]] if scope[0] == "volume" else self.media_totals(node)
            records.append((node, scope, totals))

        column, descending = self.catalog_sort
        if column == 0:
            records.sort(key=lambda record: record[0].text(0).casefold(), reverse=descending)
        elif column is not None:
            field = self.catalog_columns[column]
            known = [record for record in records if record[2][field] is not None]
            unknown = [record for record in records if record[2][field] is None]
            known.sort(key=lambda record: record[2][field], reverse=descending)
            records = known + unknown
        second = "Kategori" if self.scope == ALL else "Jenis"
        self.table.header().setStretchLastSection(False)
        self.table.setHeaderLabels(["Nama", second, "Terindeks", "Kapasitas", "Ruang kosong", "Folder", "Berkas", "Diindeks"])
        for column, width in enumerate([132, 102, 102, 118, 88, 88, 150], 1):
            self.table.setColumnHidden(column, False)
            self.table.setColumnWidth(column, width)
        for node, scope, totals in records[offset:offset + PAGE]:
            if scope[0] == "volume":
                category = self.groups.get(totals["category"], "Tanpa kategori")
                kind = category if self.scope == ALL else "Katalog"
            else:
                kind = f'Kategori · {totals["count"]} media'
            date = "—"
            if totals["scanned_at"]:
                stamp = QDateTime.fromString(totals["scanned_at"] + "Z", Qt.DateFormat.ISODate)
                date = stamp.toLocalTime().toString("dd MMM yyyy HH:mm")
            values = [node.text(0), kind, format_size(totals["indexed_size"]),
                      format_size(totals["capacity"]), format_size(totals["free_space"]),
                      f'{totals["folders"]:,}', f'{totals["files"]:,}', date]
            row = QTreeWidgetItem(values)
            if totals["capacity"] and totals["free_space"] is not None:
                ratio = totals["free_space"] / totals["capacity"]
                row.setData(4, appearance.SpaceDelegate.ratio_role, ratio)
                row.setToolTip(4, f"{ratio:.1%} ruang kosong")
            row.setToolTip(0, values[0])
            row.setToolTip(1, values[1])
            row.setData(0, ROLE, scope)
            if scope[0] == "volume":
                self.set_media_icon(row, scope[1], False)
            else:
                row.setIcon(0, appearance.icon("folder", "#db972c"))
            self.table.addTopLevelItem(row)
        empty = "Belum ada katalog." if self.scope == ALL else "Kategori ini kosong."
        self.show_page(offset, len(children) - offset, empty + " Pilih Tambah media.")

    def sort_clicked(self, column):
        if self.browsing_entries:
            if column not in self.sort_columns:
                return
            previous, descending = self.entry_sort
            self.entry_sort = (column, not descending if previous == column else column != 0)
        elif column in self.catalog_columns:
            previous, descending = self.catalog_sort
            self.catalog_sort = (column, not descending if previous == column else column != 0)
        else:
            return
        self.reset()

    def refresh(self):
        query = self.search.text().strip()
        kind = self.kind.currentData()
        searching = bool(query or kind is not None)
        offset = self.page * PAGE
        self.up.setEnabled(self.scope != ALL or searching)
        segments = []
        node = self.tree.currentItem()
        while node:
            segments.append(node.text(0))
            node = node.parent()
        location = "  ›  ".join(reversed(segments))
        if searching:
            location += "  ›  Hasil pencarian"
        elif self.folder:
            location += "  ›  " + display_path(self.folder)
        self.path.setText(location)
        self.table.clear()
        self.copy.setEnabled(False)
        self.browsing_entries = bool(self.media) or searching
        column, descending = self.entry_sort if self.browsing_entries else self.catalog_sort
        header = self.table.header()
        header.setSortIndicatorShown(column is not None)
        if column is not None:
            order = Qt.SortOrder.DescendingOrder if descending else Qt.SortOrder.AscendingOrder
            header.setSortIndicator(column, order)
        mode = QTreeWidget.SelectionMode
        self.table.setSelectionMode(mode.ExtendedSelection if self.browsing_entries else mode.SingleSelection)
        self.copy.setVisible(self.browsing_entries)
        if not self.media and not searching:
            self.show_children(offset)
            return
        rows = self.catalog.browse(self.scope, self.folder, query, kind, offset, PAGE + 1,
                                   self.sort_columns.get(column), descending)
        self.table.setHeaderLabels(["Nama", "Media", "Folder", "Ukuran", "Diubah"])
        for column, width in enumerate([130, 160, 100, 148], 1):
            self.table.setColumnWidth(column, width)
        self.table.setColumnHidden(5, True)
        self.table.setColumnHidden(6, True)
        self.table.setColumnHidden(7, True)
        self.table.setColumnHidden(1, bool(self.media))
        self.table.setColumnHidden(2, not searching)
        self.table.header().setStretchLastSection(True)
        thumbnails = self.catalog.thumbnails(rows[:PAGE])
        for row in rows[:PAGE]:
            size = format_size(row["size"])
            date = QDateTime.fromSecsSinceEpoch(int(row["modified"])).toString("dd MMM yyyy HH:mm")
            item = QTreeWidgetItem([row["name"], row["media"], "/" + display_path(row["parent"]),
                                    size, date if row["date_known"] else "—"])
            picture = thumbnails.get((row["volume_id"], row["path"]))
            pixmap = QPixmap()
            if picture and pixmap.loadFromData(picture):
                icon = QIcon(pixmap)
            elif row["directory"]:
                icon = appearance.icon("folder", "#db972c")
            else:
                icon = appearance.file_icon(row["name"])
            item.setIcon(0, icon)
            item.setData(0, ROLE, (row["volume_id"], row["path"], row["directory"]))
            if not self.media:
                self.set_media_icon(item, row["volume_id"], False, 1)
            item.setData(3, ROLE, row["size"])
            if row["size"] is not None:
                item.setToolTip(3, f'{row["size"]:,} byte')
            else:
                item.setToolTip(3, "Data ukuran belum lengkap")
            item.setToolTip(0, row["media"] + " / " + display_path(row["path"]))
            self.table.addTopLevelItem(item)
        message = "Tidak ada hasil dalam pilihan ini." if searching else "Folder ini kosong."
        self.show_page(offset, len(rows), message)

    def show_page(self, offset, count, message):
        self.table.setVisible(count > 0)
        self.blank.setVisible(count <= 0)
        self.empty.setText(message)
        self.previous.setEnabled(self.page > 0)
        self.next.setEnabled(count > PAGE)
        self.page_label = f"{offset+1:,}–{offset+min(PAGE,count):,}" if count > 0 else ""
        self.info.setText(self.page_label)

    def clear_search(self):
        self.search.clear()
        self.timer.stop()
        self.kind.blockSignals(True)
        self.kind.setCurrentIndex(0)
        self.kind.blockSignals(False)

    def go_up(self):
        if self.search.text().strip() or self.kind.currentIndex():
            self.clear_search()
        elif self.folder:
            self.folder = os.path.dirname(self.folder)
        else:
            parent = self.tree.currentItem().parent()
            self.tree.setCurrentItem(parent or self.nodes[ALL])
            return
        self.reset()

    def open_item(self, item):
        data = item.data(0, ROLE)
        if len(data) == 2:
            node = self.nodes[tuple(data)]
            self.tree.setCurrentItem(node)
            self.tree.scrollToItem(node)
            return
        key, path, directory = data
        if directory != 1:
            self.open_file(key, bytes(path))
            return
        self.clear_search()
        self.tree.setCurrentItem(self.nodes["volume", key])
        self.folder = bytes(path)
        self.reset()

    def open_file(self, key, path):
        volume = self.volumes[key]
        try:
            target = self.catalog.local_path(volume, path)
            if not target.is_file() or not self.catalog.is_local_entry(key, path):
                raise OSError("Berkas asli tidak tersedia di lokasi ini.")
            environment = system_environment()
            if environment is not None:
                process_environment = QProcessEnvironment()
                for name, value in environment.items():
                    process_environment.insert(name, value)
                process = QProcess()
                process.setProcessEnvironment(process_environment)
                process.setProgram("xdg-open")
                process.setArguments([str(target)])
                started = process.startDetached()
                opened = started[0] if isinstance(started, tuple) else started
            else:
                opened = QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))
            if not opened:
                raise OSError("Periksa aplikasi bawaan untuk jenis berkas ini.")
        except (OSError, RuntimeError) as error:
            QMessageBox.warning(self, "Berkas tidak dapat dibuka",
                                f'Periksa media “{volume["label"]}” dan lokasi berkas.\n{error}')

    def selection_changed(self):
        selected = self.table.selectedItems()
        self.copy.setEnabled(bool(selected))
        self.selection_status.clear()
        self.selection_status.setToolTip("")
        if not selected or len(selected[0].data(0, ROLE)) != 3:
            return
        sizes = [item.data(3, ROLE) for item in self.selection_roots(selected)]
        total = sum(size for size in sizes if size is not None)
        prefix = f"{len(selected)} item dipilih"
        if None in sizes:
            text = f"{prefix} · Ukuran belum lengkap"
        else:
            text = f"{prefix} · Total {format_size(total)}"
            self.selection_status.setToolTip(f"{total:,} byte")
        self.selection_status.setText(text)

    @staticmethod
    def selection_roots(selected):
        # A selected folder already includes descendants from the same volume.
        paths = {}
        for item in selected:
            volume_id, path, _ = item.data(0, ROLE)
            paths[volume_id, bytes(path)] = item
        for (volume_id, path), item in paths.items():
            parent = os.path.dirname(path)
            while parent and (volume_id, parent) not in paths:
                parent = os.path.dirname(parent)
            if not parent:
                yield item

    def selected_entries(self, roots_only=False):
        selected = self.table.selectedItems()
        entries = []
        for item in self.selection_roots(selected) if roots_only else selected:
            data = item.data(0, ROLE)
            if len(data) == 3:
                entries.append((self.volumes[data[0]], bytes(data[1])))
        return entries

    def show_media_info(self, item):
        key, path, _ = item.data(0, ROLE)
        _, _, _, content, picture = self.catalog.properties(key, path)

        dialog = QDialog(self)
        dialog.setWindowTitle("Info media")
        layout = QVBoxLayout(dialog)
        location = QLabel(display_path(path))
        location.setTextFormat(Qt.TextFormat.PlainText)
        location.setWordWrap(True)
        layout.addWidget(location)
        if picture:
            pixmap = QPixmap()
            if pixmap.loadFromData(picture):
                preview = QLabel()
                preview.setPixmap(pixmap)
                layout.addWidget(preview)
        if content:
            details = QPlainTextEdit()
            details.setReadOnly(True)
            details.setPlainText(content)
            layout.addWidget(details)
        elif not picture:
            layout.addWidget(QLabel("Belum ada info media yang tersimpan."))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.resize(440, dialog.sizeHint().height())
        dialog.exec()
        dialog.deleteLater()

    def file_menu(self, point):
        item = self.table.itemAt(point)
        if not item or self.worker or self.file_job or len(item.data(0, ROLE)) != 3:
            return
        if not item.isSelected():
            self.table.clearSelection()
            item.setSelected(True)
        items = self.selected_entries(roots_only=True)
        menu = QMenu(self)
        info = None
        if not item.data(0, ROLE)[2] and len(self.table.selectedItems()) == 1:
            info = menu.addAction("Info media…")
            menu.addSeparator()
        copy = menu.addAction(QIcon.fromTheme("edit-copy"), "Salin ke…")
        move = menu.addAction(QIcon.fromTheme("edit-cut"), "Pindahkan ke…")
        menu.addSeparator()
        delete = menu.addAction(QIcon.fromTheme("edit-delete"), "Hapus…")
        selected = menu.exec(self.table.viewport().mapToGlobal(point))
        menu.deleteLater()
        if info is not None and selected == info:
            self.show_media_info(item)
        elif selected == delete:
            self.confirm_delete(items)
        elif selected in (copy, move):
            action = "copy" if selected == copy else "move"
            title = "Salin ke folder" if action == "copy" else "Pindahkan ke folder"
            destination = QFileDialog.getExistingDirectory(self, title, str(Path.home()))
            if destination:
                self.start_file_job(items, action, destination)

    def confirm_delete(self, items):
        dialog = QDialog(self)
        dialog.setWindowTitle("Hapus pilihan")
        layout = QVBoxLayout(dialog)
        layout.addWidget(label(f"Hapus {len(items)} pilihan?", "font-weight: 600"))
        names = QTreeWidget(dialog)
        names.setHeaderLabels(["Media", "Lokasi"])
        names.setRootIsDecorated(False)
        names.setMaximumHeight(min(200, 42 + len(items) * 36))
        for volume, path in items:
            row = QTreeWidgetItem([volume["label"], display_path(path)])
            row.setToolTip(1, display_path(path))
            names.addTopLevelItem(row)
        layout.addWidget(names)

        checkbox = QCheckBox("Hapus juga dari media, termasuk seluruh isi folder", dialog)
        checkbox.setEnabled(all(v["root"] for v, _ in items))
        layout.addWidget(checkbox)
        warning = label()
        layout.addWidget(warning)
        buttons = QDialogButtonBox(dialog)
        delete = buttons.addButton("Hapus dari indeks", QDialogButtonBox.ButtonRole.DestructiveRole)
        cancel = buttons.addButton("Batal", QDialogButtonBox.ButtonRole.RejectRole)
        delete.setAutoDefault(False)
        cancel.setDefault(True)
        cancel.setFocus()
        delete.clicked.connect(dialog.accept)
        cancel.clicked.connect(dialog.reject)
        layout.addWidget(buttons)

        def explain(checked):
            if checked:
                warning.setText("Semua pilihan beserta isi folder akan dihapus permanen tanpa melalui tempat sampah.")
                delete.setText("Hapus permanen")
            else:
                warning.setText("Hanya entri indeks beserta isi folder yang dihapus. Data asli tetap tersimpan.")
                delete.setText("Hapus dari indeks")

        checkbox.toggled.connect(explain)
        explain(False)
        dialog.resize(540, dialog.sizeHint().height())
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        action = "delete" if checkbox.isChecked() else "forget"
        dialog.deleteLater()
        if accepted:
            self.start_file_job(items, action)

    def start_file_job(self, items, action, destination=None):
        self.file_job = FileJob(self.catalog, items, action, destination)
        self.file_job.finished.connect(self.file_finished)
        self.busy(True)
        self.stop.hide()
        self.file_bar.setRange(0, len(items) * 100)
        self.file_bar.setValue(0)
        self.file_bar.show()
        self.file_job.progress.connect(self.file_progress)
        self.file_job.start()

    def file_progress(self, index, total, percent):
        actions = {"copy": "Menyalin", "move": "Memindahkan", "delete": "Menghapus",
                   "forget": "Menghapus dari indeks"}
        self.file_bar.setValue((index - 1) * 100 + percent)
        self.statusBar().showMessage(f"{actions[self.file_job.action]} {index} dari {total}…")

    def reload_current_view(self):
        folder, query, kind, page = self.folder, self.search.text(), self.kind.currentIndex(), self.page
        self.reload(self.scope)
        self.folder = folder
        self.search.setText(query)
        self.timer.stop()
        self.kind.setCurrentIndex(kind)
        self.page = page
        self.refresh()
        if page and not self.table.topLevelItemCount():
            self.turn(-1)

    def file_finished(self):
        self.file_bar.hide()
        job, self.file_job = self.file_job, None
        job.deleteLater()
        self.busy(False)
        self.statusBar().clearMessage()
        self.reload_current_view()
        completed = len(job.items) - len(job.errors)
        summary = f"{completed} dari {len(job.items)} pilihan selesai."
        self.statusBar().showMessage(summary, 5000)
        if job.errors:
            dialog = QMessageBox(self)
            dialog.setWindowTitle("Sebagian operasi belum selesai")
            dialog.setTextFormat(Qt.TextFormat.PlainText)
            dialog.setText(summary)
            dialog.setInformativeText(job.errors[0])
            dialog.setDetailedText("\n".join(job.errors))
            dialog.exec()

    def copy_location(self):
        locations = []
        for media, path in self.selected_entries():
            root = media["root"] or media["label"] + ":"
            locations.append(os.path.join(root, display_path(path)))
        QApplication.clipboard().setText("\n".join(locations))
        self.statusBar().showMessage("Lokasi disalin", 2500)

    def change(self, action):
        try:
            return action()
        except sqlite3.IntegrityError:
            QMessageBox.warning(self, "Kategori", "Nama kategori sudah dipakai pada tingkat ini.")
        except sqlite3.Error as error:
            QMessageBox.warning(self, "Katalog", str(error))

    def new_category(self, parent):
        title = "Subkategori baru" if parent else "Kategori utama baru"
        name, ok = QInputDialog.getText(self, title, "Nama kategori")
        if ok and name.strip():
            key = self.change(lambda: self.catalog.create_category(name, parent))
            if key:
                self.clear_search()
                self.reload(("category", key))

    def context_menu(self, point):
        item = self.tree.itemAt(point)
        if item:
            self.tree.setCurrentItem(item)
            self.manage()

    def manage(self):
        if self.worker or self.file_job:
            return
        menu = QMenu(self)
        group, key = self.scope
        if group == "category":
            menu.addAction("Tambah subkategori…", lambda: self.new_category(key))
            menu.addAction("Tambah media…", self.add_media)
        elif self.media:
            menu.addAction("Pindahkan ke kategori…", self.move_media)
        else:
            menu.addAction("Kategori utama baru…", lambda: self.new_category(None))
        if group in ("volume", "category"):
            menu.addAction("Ganti nama…", self.rename)
            menu.addSeparator()
            title = "Hapus katalog media…" if self.media else "Hapus kategori…"
            menu.addAction(QIcon.fromTheme("edit-delete"), title, self.remove_selected)
        menu.exec(self.cursor().pos())
        menu.deleteLater()

    def rename(self):
        name, ok = QInputDialog.getText(self, "Ganti nama", "Nama", text=self.heading.text())
        if ok and name.strip():
            self.change(lambda: self.catalog.rename(*self.scope, name))
            self.reload(self.scope)

    def remove_selected(self):
        group, key = self.scope
        if self.worker or group not in ("volume", "category"):
            return
        parent = self.tree.currentItem().parent()
        destination = tuple(parent.data(0, ROLE)) if parent else ALL
        dialog = QMessageBox(self)
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        if self.media:
            dialog.setWindowTitle("Hapus katalog media")
            dialog.setText(f'Hapus katalog media “{self.media["label"]}”?')
            dialog.setInformativeText(
                f'{self.media["files"]:,} berkas dan {self.media["folders"]:,} folder akan '
                'dihapus dari indeks beserta catatannya. Berkas asli tetap tersimpan di media.'
            )
            remove = self.catalog.remove_volume
        else:
            dialog.setWindowTitle("Hapus kategori")
            dialog.setText(f'Hapus kategori “{self.groups[key]}”?')
            message = "Semua subkategori naik satu tingkat. "
            message += ("Media langsung dipindahkan ke kategori induk." if parent
                        else "Media di tingkat ini masuk ke Tanpa kategori.")
            dialog.setInformativeText(message)
            remove = self.catalog.remove_category
        delete = dialog.addButton("Hapus", QMessageBox.ButtonRole.DestructiveRole)
        cancel = dialog.addButton("Batal", QMessageBox.ButtonRole.RejectRole)
        dialog.setDefaultButton(cancel)
        dialog.exec()
        if dialog.clickedButton() == delete:
            self.change(lambda: remove(key))
            self.reload(destination)

    def choose_category(self):
        keys = [None, *self.groups]
        names = ["Tanpa kategori", *self.groups.values()]
        dialog = QInputDialog(self)
        dialog.setWindowTitle("Kategori media")
        dialog.setLabelText("Simpan indeks di")
        dialog.setComboBoxItems(names)
        combo = dialog.findChild(QComboBox)
        combo.setCurrentIndex(keys.index(self.category))
        if dialog.exec():
            return True, keys[combo.currentIndex()]
        return False, None

    def move_media(self):
        ok, category = self.choose_category()
        if ok:
            self.change(lambda: self.catalog.move_volume(self.scope[1], category))
            self.reload(self.scope)

    def add_media(self):
        picker = MediaPicker(self)
        if not picker.exec():
            return
        root = picker.root
        try:
            matches = self.catalog.existing_media(root)
        except (OSError, sqlite3.Error, ValueError) as error:
            QMessageBox.warning(self, "Media tidak dapat diperiksa", str(error))
            return
        if matches and not self.confirm_duplicate(matches):
            return
        name, ok = QInputDialog.getText(self, "Tambah media", "Nama media", text=Path(root).name or root)
        if ok and name.strip():
            ok, category = self.choose_category()
            if ok:
                self.start_scan(root, name.strip(), None, category)

    def confirm_duplicate(self, matches):
        dialog = QMessageBox(self)
        dialog.setIcon(QMessageBox.Icon.Warning)
        dialog.setWindowTitle("Media sudah terdaftar")
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setText("Lokasi atau media ini sudah ada di katalog.")
        dialog.setInformativeText("\n".join(
            f'{row["label"]} · {self.groups.get(row["category"], "Tanpa kategori")} · {row["root"]}'
            for row in matches
        ))
        existing = dialog.addButton("Buka katalog", QMessageBox.ButtonRole.ActionRole)
        duplicate = dialog.addButton("Tetap tambahkan", QMessageBox.ButtonRole.AcceptRole)
        cancel = dialog.addButton("Batal", QMessageBox.ButtonRole.RejectRole)
        dialog.setDefaultButton(cancel)
        dialog.exec()
        if dialog.clickedButton() == existing:
            self.reload(("volume", matches[0]["id"]))
        return dialog.clickedButton() == duplicate

    def sync_media(self, selected=None):
        self.worker = MediaSync(self.catalog, selected)
        self.worker.finished.connect(self.sync_finished)
        self.worker.progress.connect(self.statusBar().showMessage)
        self.busy(True)
        self.statusBar().showMessage("Memeriksa media yang terhubung…")
        self.worker.start()

    def sync_finished(self):
        worker, self.worker = self.worker, None
        worker.deleteLater()
        self.busy(False)
        if worker.selected is not None:
            for key in worker.selected:
                log = self.catalog.changes.get(key)
                if worker.cancel.is_set() or not log or log.fd < 0:
                    self.retry_after[key] = time.monotonic() + 60
            if worker.cancel.is_set():
                self.auto_sync.setChecked(False)
        self.reload_current_view()
        state = "Sinkronisasi dibatalkan" if worker.cancel.is_set() else "Sinkronisasi selesai"
        summary = f"{state} · {worker.updated} diperbarui · {worker.offline} offline"
        summary += f" · {worker.added:,} baru · {worker.modified:,} berubah · {worker.removed:,} dihapus"
        if worker.errors:
            summary += f" · {len(worker.errors)} gagal"
            if worker.selected is None:
                QMessageBox.warning(self, "Sinkronisasi", summary + "\n\n" + "\n".join(worker.errors))
            else:
                summary += " · " + worker.errors[0]
        self.statusBar().showMessage(summary, 10000)

    def rescan(self):
        self.start_scan(self.media["root"], self.media["label"], self.media["id"], self.category)

    def start_scan(self, root, name, volume, category):
        self.worker = Scanner(self.catalog, root, name, volume, category)
        self.worker.finished.connect(self.finished)
        self.worker.progress.connect(self.progress)
        self.busy(True)
        self.progress(0, 0)
        self.worker.start()

    def busy(self, state):
        self.database_menu.setEnabled(not state)
        self.auto_sync.setEnabled(not state)
        if state and self.worker:
            self.file_bar.setRange(0, 0)
            self.file_bar.setAccessibleName("Progres pengindeksan")
            self.file_bar.show()
        elif not state:
            self.file_bar.hide()
            self.file_bar.setAccessibleName("Progres operasi berkas")
        self.sub.setEnabled(self.scope[0] == "category" and not state)
        for widget in (self.add, self.sync, self.create, self.move, self.scan_again):
            widget.setEnabled(not state)
        self.stop.setVisible(state)

    def progress(self, files, folders):
        self.statusBar().showMessage(f"Mengindeks…   {files:,} berkas   ·   {folders:,} folder")

    def finished(self):
        worker, self.worker = self.worker, None
        self.busy(False)
        worker.deleteLater()
        self.statusBar().clearMessage()
        if worker.error:
            QMessageBox.warning(self, "Pemindaian gagal", worker.error)
        elif worker.result:
            key, skipped = worker.result
            self.clear_search()
            self.reload(("volume", key))
            self.statusBar().showMessage(f"Indeks disimpan. {skipped:,} entri tidak terbaca.", 6000)
        else:
            self.statusBar().showMessage("Pemindaian dibatalkan.", 3000)

    def closeEvent(self, event):
        if self.database_job:
            self.database_job.finished.connect(self.close)
            event.ignore()
        elif self.file_job:
            self.file_job.finished.connect(self.close)
            event.ignore()
        elif self.worker:
            self.worker.cancel.set()
            self.worker.finished.connect(self.close)
            event.ignore()
        else:
            event.accept()


def main():
    catalog = Catalog(DATA_ROOT / "cd-catalogue" / "catalog.sqlite3")
    if sys.argv[1:] == ["--update"]:
        failures = 0
        for volume in catalog.volumes():
            if volume["root"]:
                try:
                    catalog.sync(volume, Event(), lambda *_: None)
                except (OSError, sqlite3.Error) as error:
                    print(volume["label"], error, file=sys.stderr)
                    failures += 1
        return int(bool(failures))
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_NAME)
    window = Window(catalog)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
