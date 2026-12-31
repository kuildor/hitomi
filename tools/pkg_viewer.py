#!/usr/bin/env python3
"""Read-only on-demand GUI browser for GKPR (RPKG v1) .pc_package archives.

Reads metadata and dependency graphs directly from the archive header and loads
individual resources on demand by offset/size without unpacking to disk.

Requirements:
  - Python 3.10+
  - PySide6 (system python3 or venv)
  - Optional: ffmpeg / ffprobe / ffplay for GFXV (.usm) inspection, playback, and MP4 export

Usage:
  python3 tools/pkg_viewer.py [path/to/archive.pc_package]
"""

from __future__ import annotations

import atexit
import collections
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PySide6.QtCore import (
    QAbstractTableModel,
    QModelIndex,
    QObject,
    Qt,
    QThread,
    QTimer,
    Signal,
    Slot,
)
from PySide6.QtGui import QAction, QColor, QFont, QPalette
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSplitter,
    QStatusBar,
    QTableView,
    QTabWidget,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

UUID_RE = re.compile(
    rb"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)
ASCII_RE = re.compile(rb"[\x20-\x7e]{4,160}")
USM_NAME_RE = re.compile(rb"[A-Za-z0-9_.\-/]{3,120}\.usm", re.IGNORECASE)
JSON_TYPES = frozenset({"REPO", "BLOB", "WMDA"})

DEFAULT_PKG_CANDIDATES = (
    Path(__file__).resolve().parent.parent.parent
    / "Runtime"
    / "common"
    / "fullgame_temp.packagedefinition"
    / "2A247F1062907D0772723DC39FD64A36.pc_package",
)


@dataclass(slots=True)
class PackageEntry:
    index: int
    rid: int
    rid_hex: str
    rtype: str
    offset: int
    size: int
    dep_size: int
    sys_mem: int
    vid_mem: int
    gpu_mem: int
    deps: list[int]
    rev_deps: list[int]
    hint: str = ""


class GkprArchive:
    """Read-only GKPR archive reader with full dependency graph."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.file_size = path.stat().st_size
        self.entries: list[PackageEntry] = []
        self.by_rid: dict[int, PackageEntry] = {}
        self.by_hex: dict[str, PackageEntry] = {}
        self.type_counts: collections.Counter[str] = collections.Counter()
        self._load_header()

    def _load_header(self) -> None:
        with self.path.open("rb") as f:
            magic = f.read(4)
            if magic != b"GKPR":
                raise ValueError(f"Unsupported magic {magic!r}, expected b'GKPR'")
            hdr = f.read(0x24)
            count, t1_size, meta_size = struct.unpack_from("<III", hdr, 0x18)
            t1 = f.read(t1_size)
            meta = f.read(meta_size)

        offsets = [struct.unpack_from("<QQ", t1, i * 16) for i in range(count)]
        pos = 0
        rev_map: dict[int, list[int]] = {}
        for i in range(count):
            rid, off = offsets[i]
            nxt = offsets[i + 1][1] if i + 1 < count else self.file_size
            rtype_raw = meta[pos : pos + 4][::-1].decode("ascii", errors="replace")
            rtype = "".join(c if c.isalnum() else "_" for c in rtype_raw)
            dep_sz, _unk, sys_mem, vid_mem, gpu_mem = struct.unpack_from("<IIIII", meta, pos + 4)
            raw_dep = meta[pos + 24 : pos + 24 + dep_sz]
            pos += 24 + dep_sz

            deps: list[int] = []
            if dep_sz >= 4:
                nd = struct.unpack_from("<I", raw_dep, 0)[0] & 0x7FFFFFFF
                if 4 + nd * 9 == dep_sz:
                    deps = list(struct.unpack_from(f"<{nd}Q", raw_dep, 4))
                    for d in deps:
                        rev_map.setdefault(d, []).append(rid)

            rid_hex = f"{rid:016X}"
            entry = PackageEntry(
                index=i,
                rid=rid,
                rid_hex=rid_hex,
                rtype=rtype,
                offset=off,
                size=nxt - off,
                dep_size=dep_sz,
                sys_mem=sys_mem,
                vid_mem=vid_mem,
                gpu_mem=gpu_mem,
                deps=deps,
                rev_deps=[],
            )
            self.entries.append(entry)
            self.by_rid[rid] = entry
            self.by_hex[rid_hex] = entry
            self.type_counts[rtype] += 1

        for entry in self.entries:
            entry.rev_deps = rev_map.get(entry.rid, [])

        # Fast initial hints for tiny sets (GFXV headers and WMDA scene names)
        with self.path.open("rb") as f:
            for entry in self.entries:
                if entry.rtype == "GFXV":
                    entry.hint = _extract_gfxv_name(_read_slice(f, entry, 4096))
                elif entry.rtype == "WMDA":
                    entry.hint = _extract_wmda_scene(_read_slice(f, entry, 4096))

    def read_bytes(self, entry: PackageEntry, max_bytes: int | None = None) -> bytes:
        with self.path.open("rb") as f:
            return _read_slice(f, entry, max_bytes)


def _read_slice(f: Any, entry: PackageEntry, max_bytes: int | None = None) -> bytes:
    n = entry.size if max_bytes is None else min(entry.size, max_bytes)
    f.seek(entry.offset)
    return f.read(n)


def _extract_gfxv_name(data: bytes) -> str:
    m = USM_NAME_RE.search(data)
    return m.group(0).decode("ascii", errors="ignore") if m else ""


def _extract_wmda_scene(data: bytes) -> str:
    m = re.search(rb'"scene"\s*:\s*"([^"]+)"', data)
    return m.group(1).decode("utf-8", errors="ignore") if m else ""


def _extract_wbnk_info(data: bytes) -> tuple[str, list[tuple[int, int, int]]]:
    event_name = ""
    if len(data) >= 4:
        nlen = struct.unpack_from("<I", data, 0)[0]
        if 1 <= nlen <= 256 and 4 + nlen <= len(data):
            raw = data[4 : 4 + nlen]
            if all(32 <= b < 127 for b in raw):
                event_name = raw.decode("ascii")
    wems: list[tuple[int, int, int]] = []
    didx = data.find(b"DIDX")
    if didx != -1 and didx + 8 <= len(data):
        dsize = struct.unpack_from("<I", data, didx + 4)[0]
        base = didx + 8
        count = dsize // 12
        for i in range(min(count, 2000)):
            if base + (i + 1) * 12 > len(data):
                break
            wem_id, woff, wlen = struct.unpack_from("<III", data, base + i * 12)
            wems.append((wem_id, woff, wlen))
    return event_name, wems


def _extract_wwfx_names(data: bytes) -> list[str]:
    names: list[str] = []
    seen: set[str] = set()
    for m in ASCII_RE.finditer(data):
        s = m.group(0).decode("ascii", errors="ignore")
        if s not in seen and any(c.isalpha() for c in s):
            seen.add(s)
            names.append(s)
    return names


def _format_size(num: int) -> str:
    if num < 1024:
        return f"{num} B"
    if num < 1024 * 1024:
        return f"{num / 1024:.1f} KB"
    if num < 1024 * 1024 * 1024:
        return f"{num / (1024 * 1024):.2f} MB"
    return f"{num / (1024 * 1024 * 1024):.2f} GB"


def _hex_dump(data: bytes, base_offset: int = 0) -> str:
    lines: list[str] = []
    for off in range(0, len(data), 16):
        chunk = data[off : off + 16]
        hex_part = " ".join(f"{b:02X}" for b in chunk)
        ascii_part = "".join(chr(b) if 32 <= b < 127 else "." for b in chunk)
        lines.append(f"{base_offset + off:08X}  {hex_part:<47}  |{ascii_part}|")
    return "\n".join(lines)


def _format_strings_and_uuids(data: bytes, max_strings: int = 4000) -> str:
    uuids = sorted({m.group(0).decode("ascii") for m in UUID_RE.finditer(data)})
    strings: list[str] = []
    seen: set[str] = set()
    truncated = False
    for m in ASCII_RE.finditer(data):
        s = m.group(0).decode("ascii", errors="ignore")
        if s not in seen:
            seen.add(s)
            strings.append(s)
            if len(strings) >= max_strings:
                truncated = True
                break
    parts: list[str] = []
    if uuids:
        parts.append(f"=== UUIDs ({len(uuids)}) ===")
        parts.extend(uuids)
        parts.append("")
    parts.append(f"=== Printable ASCII Strings ({len(strings)}{'+' if truncated else ''}) ===")
    parts.extend(strings)
    if truncated:
        parts.append("... (truncated)")
    return "\n".join(parts)


class EntryTableModel(QAbstractTableModel):
    HEADERS = ("Hash", "Type", "Size", "Deps", "Used By", "Name / Hint")

    def __init__(self) -> None:
        super().__init__()
        self._all_entries: list[PackageEntry] = []
        self._entries: list[PackageEntry] = []
        self._type_filter = ""
        self._text_filter = ""
        self._sort_col = 0
        self._sort_order = Qt.SortOrder.AscendingOrder

    def set_entries(self, entries: list[PackageEntry]) -> None:
        self._all_entries = entries
        self._rebuild()

    def set_filters(self, type_filter: str, text_filter: str) -> None:
        self._type_filter = type_filter
        self._text_filter = text_filter.strip().lower()
        self._rebuild()

    def sort(self, column: int, order: Qt.SortOrder = Qt.SortOrder.AscendingOrder) -> None:
        self._sort_col = column
        self._sort_order = order
        self._rebuild()

    def _rebuild(self) -> None:
        tf = self._type_filter
        sf = self._text_filter
        if not tf and not sf:
            rows = list(self._all_entries)
        else:
            rows = [
                e
                for e in self._all_entries
                if (not tf or e.rtype == tf)
                and (not sf or sf in e.rid_hex.lower() or sf in e.rtype.lower() or sf in e.hint.lower())
            ]
        col = self._sort_col
        rev = self._sort_order == Qt.SortOrder.DescendingOrder
        if col == 0:
            rows.sort(key=lambda e: e.rid, reverse=rev)
        elif col == 1:
            rows.sort(key=lambda e: e.rtype, reverse=rev)
        elif col == 2:
            rows.sort(key=lambda e: e.size, reverse=rev)
        elif col == 3:
            rows.sort(key=lambda e: len(e.deps), reverse=rev)
        elif col == 4:
            rows.sort(key=lambda e: len(e.rev_deps), reverse=rev)
        elif col == 5:
            rows.sort(key=lambda e: e.hint.lower(), reverse=rev)

        self.beginResetModel()
        self._entries = rows
        self.endResetModel()

    def row_for_entry(self, entry: PackageEntry) -> int:
        try:
            return self._entries.index(entry)
        except ValueError:
            return -1

    def entry_at(self, row: int) -> PackageEntry | None:
        if 0 <= row < len(self._entries):
            return self._entries[row]
        return None

    def notify_hints_updated(self) -> None:
        if self._entries:
            top_left = self.index(0, 5)
            bottom_right = self.index(len(self._entries) - 1, 5)
            self.dataChanged.emit(top_left, bottom_right, [Qt.ItemDataRole.DisplayRole])

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._entries)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.HEADERS)

    def headerData(
        self,
        section: int,
        orientation: Qt.Orientation,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> Any:
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self.HEADERS[section]
        return None

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid():
            return None
        e = self._entries[index.row()]
        col = index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            if col == 0:
                return e.rid_hex
            if col == 1:
                return e.rtype
            if col == 2:
                return _format_size(e.size)
            if col == 3:
                return len(e.deps)
            if col == 4:
                return len(e.rev_deps)
            if col == 5:
                return e.hint
        elif role == Qt.ItemDataRole.TextAlignmentRole and col in (2, 3, 4):
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return None


class LoadArchiveWorker(QObject):
    finished = Signal(object)
    failed = Signal(str)

    def __init__(self, path: Path) -> None:
        super().__init__()
        self.path = path

    def run(self) -> None:
        try:
            archive = GkprArchive(self.path)
            self.finished.emit(archive)
        except Exception as exc:
            self.failed.emit(str(exc))


class IndexHintsWorker(QObject):
    progress = Signal(int, int)
    finished = Signal(int)
    failed = Signal(str)

    def __init__(self, archive: GkprArchive) -> None:
        super().__init__()
        self.archive = archive
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    def run(self) -> None:
        try:
            targets = [e for e in self.archive.entries if e.rtype in ("WBNK", "WWFX")]
            total = len(targets)
            updated = 0
            with self.archive.path.open("rb") as f:
                for i, e in enumerate(targets, 1):
                    if self._cancelled:
                        break
                    data = _read_slice(f, e, 512)
                    if e.rtype == "WBNK":
                        name, _ = _extract_wbnk_info(data)
                        if name:
                            e.hint = name
                            updated += 1
                    elif e.rtype == "WWFX":
                        names = _extract_wwfx_names(data)
                        if names:
                            e.hint = names[0]
                            updated += 1
                    if i % 200 == 0 or i == total:
                        self.progress.emit(i, total)
            self.finished.emit(updated)
        except Exception as exc:
            self.failed.emit(str(exc))


class ExportMediaWorker(QObject):
    finished = Signal(str)
    failed = Signal(str)

    def __init__(self, archive: GkprArchive, entry: PackageEntry, out_path: Path) -> None:
        super().__init__()
        self.archive = archive
        self.entry = entry
        self.out_path = out_path

    def run(self) -> None:
        tmp_path: Path | None = None
        try:
            fd, tmp_name = tempfile.mkstemp(suffix=".usm", prefix="gkpr_")
            os.close(fd)
            tmp_path = Path(tmp_name)
            with self.archive.path.open("rb") as src, tmp_path.open("wb") as dst:
                src.seek(self.entry.offset)
                remaining = self.entry.size
                while remaining > 0:
                    chunk = src.read(min(remaining, 1024 * 1024))
                    if not chunk:
                        break
                    dst.write(chunk)
                    remaining -= len(chunk)
            cmd = [
                "ffmpeg",
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(tmp_path),
                "-c:v",
                "libx264",
                "-preset",
                "fast",
                "-crf",
                "20",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                str(self.out_path),
            ]
            subprocess.run(cmd, check=True, capture_output=True, text=True)
            self.finished.emit(str(self.out_path))
        except subprocess.CalledProcessError as exc:
            self.failed.emit(exc.stderr.strip() or str(exc))
        except Exception as exc:
            self.failed.emit(str(exc))
        finally:
            if tmp_path and tmp_path.exists():
                tmp_path.unlink(missing_ok=True)


def _apply_dark_palette(app: QApplication) -> None:
    app.setStyle("Fusion")
    pal = QPalette()
    pal.setColor(QPalette.ColorRole.Window, QColor(30, 32, 36))
    pal.setColor(QPalette.ColorRole.WindowText, QColor(224, 226, 230))
    pal.setColor(QPalette.ColorRole.Base, QColor(22, 24, 27))
    pal.setColor(QPalette.ColorRole.AlternateBase, QColor(34, 37, 42))
    pal.setColor(QPalette.ColorRole.Text, QColor(224, 226, 230))
    pal.setColor(QPalette.ColorRole.Button, QColor(44, 47, 54))
    pal.setColor(QPalette.ColorRole.ButtonText, QColor(224, 226, 230))
    pal.setColor(QPalette.ColorRole.Highlight, QColor(148, 38, 42))
    pal.setColor(QPalette.ColorRole.HighlightedText, QColor(255, 255, 255))
    app.setPalette(pal)


class PackageViewerWindow(QMainWindow):
    def __init__(self, initial_pkg: Path | None = None) -> None:
        super().__init__()
        self.setWindowTitle("GKPR Package Viewer")
        self.resize(1360, 820)

        self.archive: GkprArchive | None = None
        self.current_entry: PackageEntry | None = None
        self._history: list[int] = []
        self._history_idx: int = -1
        self._navigating_history = False
        self._threads: list[tuple[QThread, QObject]] = []
        self._temp_files: list[Path] = []
        atexit.register(self._cleanup_temp_files)

        self._ffmpeg_ok = shutil.which("ffmpeg") is not None
        self._ffprobe_ok = shutil.which("ffprobe") is not None
        self._ffplay_ok = shutil.which("ffplay") is not None

        self._build_ui()

        if initial_pkg and initial_pkg.is_file():
            QTimer.singleShot(0, lambda p=initial_pkg: self.open_archive(p))
        else:
            for cand in DEFAULT_PKG_CANDIDATES:
                if cand.is_file():
                    QTimer.singleShot(0, lambda p=cand: self.open_archive(p))
                    break

    def _build_ui(self) -> None:
        toolbar = QToolBar("Main")
        toolbar.setMovable(False)
        self.addToolBar(toolbar)

        self.act_open = QAction("Open .pc_package...", self)
        self.act_open.triggered.connect(self._choose_archive)
        toolbar.addAction(self.act_open)

        self.act_back = QAction("Back", self)
        self.act_back.setEnabled(False)
        self.act_back.triggered.connect(self._go_back)
        toolbar.addAction(self.act_back)

        self.act_fwd = QAction("Forward", self)
        self.act_fwd.setEnabled(False)
        self.act_fwd.triggered.connect(self._go_forward)
        toolbar.addAction(self.act_fwd)

        toolbar.addSeparator()

        self.act_index = QAction("Index WBNK/WWFX Names", self)
        self.act_index.setEnabled(False)
        self.act_index.triggered.connect(self._index_audio_names)
        toolbar.addAction(self.act_index)

        self.act_export_raw = QAction("Export Raw...", self)
        self.act_export_raw.setEnabled(False)
        self.act_export_raw.triggered.connect(self._export_raw)
        toolbar.addAction(self.act_export_raw)

        self.act_export_conv = QAction("Export Converted...", self)
        self.act_export_conv.setEnabled(False)
        self.act_export_conv.triggered.connect(self._export_converted)
        toolbar.addAction(self.act_export_conv)

        # Central layout
        central = QWidget()
        self.setCentralWidget(central)
        root_layout = QVBoxLayout(central)
        root_layout.setContentsMargins(6, 6, 6, 6)

        filter_bar = QHBoxLayout()
        filter_bar.addWidget(QLabel("Type:"))
        self.type_combo = QComboBox()
        self.type_combo.setMinimumWidth(160)
        self.type_combo.currentIndexChanged.connect(self._apply_filters)
        filter_bar.addWidget(self.type_combo)

        filter_bar.addWidget(QLabel("Search:"))
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Filter by hash, type, or name/hint...")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self._apply_filters)
        filter_bar.addWidget(self.search_edit, 1)

        self.count_label = QLabel("0 items")
        filter_bar.addWidget(self.count_label)
        root_layout.addLayout(filter_bar)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        root_layout.addWidget(splitter, 1)

        # Left resource table
        self.model = EntryTableModel()

        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setSortingEnabled(True)
        self.table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableView.SelectionMode.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(22)
        hdr = self.table.horizontalHeader()
        for col, width in ((0, 148), (1, 58), (2, 92), (3, 56), (4, 68)):
            hdr.setSectionResizeMode(col, QHeaderView.ResizeMode.Interactive)
            self.table.setColumnWidth(col, width)
        hdr.setStretchLastSection(True)
        self.table.selectionModel().currentRowChanged.connect(self._on_row_changed)
        splitter.addWidget(self.table)

        # Right inspector
        right_widget = QWidget()
        right_layout = QVBoxLayout(right_widget)
        right_layout.setContentsMargins(0, 0, 0, 0)

        self.info_label = QLabel("Select a resource to inspect.")
        self.info_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.info_label.setWordWrap(True)
        right_layout.addWidget(self.info_label)

        media_bar = QHBoxLayout()
        self.btn_play_video = QPushButton("Play Video (ffplay)")
        self.btn_play_video.setVisible(False)
        self.btn_play_video.clicked.connect(self._play_gfxv)
        media_bar.addWidget(self.btn_play_video)

        self.btn_export_mp4 = QPushButton("Export MP4 (ffmpeg)")
        self.btn_export_mp4.setVisible(False)
        self.btn_export_mp4.clicked.connect(self._export_converted)
        media_bar.addWidget(self.btn_export_mp4)

        self.btn_load_full_hex = QPushButton("Load 1 MB Hex")
        self.btn_load_full_hex.setVisible(False)
        self.btn_load_full_hex.clicked.connect(self._load_more_hex)
        media_bar.addWidget(self.btn_load_full_hex)
        media_bar.addStretch(1)
        right_layout.addLayout(media_bar)

        mono = QFont("Monospace")
        mono.setStyleHint(QFont.StyleHint.TypeWriter)
        mono.setPointSize(9)

        self.tabs = QTabWidget()
        self.preview_edit = QPlainTextEdit()
        self.preview_edit.setReadOnly(True)
        self.preview_edit.setFont(mono)
        self.tabs.addTab(self.preview_edit, "Preview")

        self.strings_edit = QPlainTextEdit()
        self.strings_edit.setReadOnly(True)
        self.strings_edit.setFont(mono)
        self.tabs.addTab(self.strings_edit, "Strings / UUIDs")

        self.hex_edit = QPlainTextEdit()
        self.hex_edit.setReadOnly(True)
        self.hex_edit.setFont(mono)
        self.tabs.addTab(self.hex_edit, "Hex")

        deps_widget = QWidget()
        deps_layout = QHBoxLayout(deps_widget)
        deps_layout.setContentsMargins(4, 4, 4, 4)

        left_deps = QVBoxLayout()
        self.deps_label = QLabel("Depends On (0)")
        left_deps.addWidget(self.deps_label)
        self.deps_list = QListWidget()
        self.deps_list.itemDoubleClicked.connect(self._jump_to_list_item)
        left_deps.addWidget(self.deps_list)

        right_deps = QVBoxLayout()
        self.rev_label = QLabel("Referenced By (0)")
        right_deps.addWidget(self.rev_label)
        self.rev_list = QListWidget()
        self.rev_list.itemDoubleClicked.connect(self._jump_to_list_item)
        right_deps.addWidget(self.rev_list)

        deps_layout.addLayout(left_deps)
        deps_layout.addLayout(right_deps)
        self.tabs.addTab(deps_widget, "Dependencies")

        right_layout.addWidget(self.tabs, 1)
        splitter.addWidget(right_widget)
        splitter.setSizes([640, 720])

        status = QStatusBar()
        self.setStatusBar(status)
        self.progress = QProgressBar()
        self.progress.setMaximumWidth(220)
        self.progress.setVisible(False)
        status.addPermanentWidget(self.progress)
        self.status_label = QLabel("Ready")
        status.addWidget(self.status_label, 1)

    @Slot()
    def _cleanup_finished_threads(self) -> None:
        self._threads = [(t, w) for (t, w) in self._threads if t.isRunning()]

    def _run_worker(self, thread: QThread, worker: QObject) -> None:
        worker.moveToThread(thread)
        thread.started.connect(worker.run)  # type: ignore[attr-defined]
        thread.finished.connect(self._cleanup_finished_threads, Qt.ConnectionType.QueuedConnection)
        thread.finished.connect(thread.deleteLater)
        self._threads.append((thread, worker))
        thread.start()

    def _choose_archive(self) -> None:
        path_str, _ = QFileDialog.getOpenFileName(
            self,
            "Open GKPR .pc_package",
            "",
            "Package Archives (*.pc_package);;All Files (*)",
        )
        if path_str:
            self.open_archive(Path(path_str))

    def open_archive(self, path: Path) -> None:
        self.status_label.setText(f"Loading header: {path.name}...")
        self.progress.setRange(0, 0)
        self.progress.setVisible(True)
        self.act_open.setEnabled(False)

        worker = LoadArchiveWorker(path)
        thread = QThread(self)
        worker.finished.connect(self._on_archive_loaded, Qt.ConnectionType.QueuedConnection)
        worker.finished.connect(thread.quit)
        worker.failed.connect(self._on_archive_failed, Qt.ConnectionType.QueuedConnection)
        worker.failed.connect(thread.quit)
        self._run_worker(thread, worker)

    @Slot(object)
    def _on_archive_loaded(self, archive: GkprArchive) -> None:
        self.archive = archive
        self.current_entry = None
        self._history.clear()
        self._history_idx = -1
        self._update_nav_actions()

        self.setWindowTitle(f"GKPR Package Viewer — {archive.path.name}")
        self.table.setSortingEnabled(False)
        self.model.set_entries(archive.entries)
        self.table.setSortingEnabled(True)

        self.type_combo.blockSignals(True)
        self.type_combo.clear()
        self.type_combo.addItem(f"ALL ({len(archive.entries)})", "")
        for rtype, cnt in archive.type_counts.most_common():
            self.type_combo.addItem(f"{rtype} ({cnt})", rtype)
        self.type_combo.blockSignals(False)

        self.act_index.setEnabled(True)
        self.act_open.setEnabled(True)
        self.progress.setVisible(False)
        self.count_label.setText(f"{self.model.rowCount()} items")
        self.status_label.setText(
            f"Loaded {len(archive.entries)} entries across {len(archive.type_counts)} types "
            f"({_format_size(archive.file_size)})"
        )

    @Slot(str)
    def _on_archive_failed(self, err: str) -> None:
        self.act_open.setEnabled(True)
        self.progress.setVisible(False)
        self.status_label.setText("Load failed")
        QMessageBox.critical(self, "Failed to open archive", err)

    def _apply_filters(self) -> None:
        tfilter = self.type_combo.currentData() or ""
        sfilter = self.search_edit.text()
        self.model.set_filters(tfilter, sfilter)
        self.count_label.setText(f"{self.model.rowCount()} items")

    def _index_audio_names(self) -> None:
        if not self.archive:
            return
        self.act_index.setEnabled(False)
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setVisible(True)
        self.status_label.setText("Indexing WBNK/WWFX names...")

        worker = IndexHintsWorker(self.archive)
        thread = QThread(self)
        worker.progress.connect(self._on_index_progress, Qt.ConnectionType.QueuedConnection)
        worker.finished.connect(self._on_index_done, Qt.ConnectionType.QueuedConnection)
        worker.finished.connect(thread.quit)
        worker.failed.connect(self._on_index_failed, Qt.ConnectionType.QueuedConnection)
        worker.failed.connect(thread.quit)
        self._run_worker(thread, worker)

    @Slot(int, int)
    def _on_index_progress(self, cur: int, total: int) -> None:
        self.progress.setValue(int(cur * 100 / max(1, total)))
        self.status_label.setText(f"Indexing WBNK/WWFX names ({cur}/{total})...")

    @Slot(int)
    def _on_index_done(self, updated: int) -> None:
        self.model.notify_hints_updated()
        self._apply_filters()
        self.progress.setVisible(False)
        self.act_index.setEnabled(True)
        self.status_label.setText(f"Indexed {updated} WBNK/WWFX names")

    @Slot(str)
    def _on_index_failed(self, err: str) -> None:
        self.progress.setVisible(False)
        self.act_index.setEnabled(True)
        QMessageBox.warning(self, "Indexing failed", err)

    def _on_row_changed(self, current: QModelIndex, _previous: QModelIndex) -> None:
        if not current.isValid():
            return
        entry = self.model.entry_at(current.row())
        if entry:
            self.show_entry(entry, push_history=not self._navigating_history)

    def _update_nav_actions(self) -> None:
        self.act_back.setEnabled(self._history_idx > 0)
        self.act_fwd.setEnabled(0 <= self._history_idx < len(self._history) - 1)

    def _go_back(self) -> None:
        if self.archive and self._history_idx > 0:
            self._history_idx -= 1
            entry = self.archive.by_rid.get(self._history[self._history_idx])
            if entry:
                self._navigating_history = True
                self._select_entry_in_table(entry)
                self.show_entry(entry, push_history=False)
                self._navigating_history = False
            self._update_nav_actions()

    def _go_forward(self) -> None:
        if self.archive and 0 <= self._history_idx < len(self._history) - 1:
            self._history_idx += 1
            entry = self.archive.by_rid.get(self._history[self._history_idx])
            if entry:
                self._navigating_history = True
                self._select_entry_in_table(entry)
                self.show_entry(entry, push_history=False)
                self._navigating_history = False
            self._update_nav_actions()

    def _select_entry_in_table(self, entry: PackageEntry) -> None:
        row = self.model.row_for_entry(entry)
        if row == -1:
            self.type_combo.blockSignals(True)
            self.type_combo.setCurrentIndex(0)
            self.type_combo.blockSignals(False)
            self.search_edit.blockSignals(True)
            self.search_edit.clear()
            self.search_edit.blockSignals(False)
            self._apply_filters()
            row = self.model.row_for_entry(entry)
        if row != -1:
            idx = self.model.index(row, 0)
            self.table.selectRow(row)
            self.table.scrollTo(idx)

    def _jump_to_list_item(self, item: QListWidgetItem) -> None:
        if not self.archive:
            return
        rid = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(rid, int) and rid in self.archive.by_rid:
            entry = self.archive.by_rid[rid]
            self._select_entry_in_table(entry)
            self.show_entry(entry, push_history=True)

    def show_entry(self, entry: PackageEntry, push_history: bool = True) -> None:
        if not self.archive:
            return
        self.current_entry = entry
        if push_history:
            if self._history_idx < len(self._history) - 1:
                self._history = self._history[: self._history_idx + 1]
            if not self._history or self._history[-1] != entry.rid:
                self._history.append(entry.rid)
                self._history_idx = len(self._history) - 1
            self._update_nav_actions()

        self.act_export_raw.setEnabled(True)
        self.act_export_conv.setEnabled(entry.rtype in JSON_TYPES or (entry.rtype == "GFXV" and self._ffmpeg_ok))
        self.btn_play_video.setVisible(entry.rtype == "GFXV" and self._ffplay_ok)
        self.btn_export_mp4.setVisible(entry.rtype == "GFXV" and self._ffmpeg_ok)
        self.btn_load_full_hex.setVisible(entry.size > 65536)

        self.info_label.setText(
            f"<b>{entry.rid_hex}.{entry.rtype}</b> &nbsp;|&nbsp; "
            f"Size: {_format_size(entry.size)} ({entry.size} B) &nbsp;|&nbsp; "
            f"Offset: 0x{entry.offset:X} &nbsp;|&nbsp; "
            f"Deps: {len(entry.deps)} &nbsp;|&nbsp; Used by: {len(entry.rev_deps)}"
            + (f"<br>Hint: {entry.hint}" if entry.hint else "")
        )

        # Read up to 2 MB for preview/strings (full read for JSON types up to 16 MB)
        if entry.rtype in JSON_TYPES:
            raw = self.archive.read_bytes(entry, 16 * 1024 * 1024)
        elif entry.rtype == "WBNK":
            raw = self.archive.read_bytes(entry, min(entry.size, 256 * 1024))
        else:
            raw = self.archive.read_bytes(entry, min(entry.size, 2 * 1024 * 1024))

        self.preview_edit.setPlainText(self._build_preview(entry, raw))
        self.strings_edit.setPlainText(_format_strings_and_uuids(raw))
        self.hex_edit.setPlainText(_hex_dump(raw[:65536]))

        # Populate dependencies
        self.deps_list.clear()
        self.deps_label.setText(f"Depends On ({len(entry.deps)})")
        for d in entry.deps[:2000]:
            target = self.archive.by_rid.get(d)
            if target:
                hint = f"  — {target.hint}" if target.hint else ""
                item = QListWidgetItem(f"{target.rid_hex}.{target.rtype} ({_format_size(target.size)}){hint}")
                item.setData(Qt.ItemDataRole.UserRole, d)
            else:
                item = QListWidgetItem(f"{d:016X} (missing)")
            self.deps_list.addItem(item)

        self.rev_list.clear()
        self.rev_label.setText(f"Referenced By ({len(entry.rev_deps)})")
        for r in entry.rev_deps[:2000]:
            parent = self.archive.by_rid.get(r)
            if parent:
                hint = f"  — {parent.hint}" if parent.hint else ""
                item = QListWidgetItem(f"{parent.rid_hex}.{parent.rtype} ({_format_size(parent.size)}){hint}")
                item.setData(Qt.ItemDataRole.UserRole, r)
                self.rev_list.addItem(item)

    def _build_preview(self, entry: PackageEntry, data: bytes) -> str:
        if entry.rtype in JSON_TYPES:
            try:
                parsed = json.loads(data.decode("utf-8", errors="replace"))
                return json.dumps(parsed, indent=2, ensure_ascii=False)
            except Exception as exc:
                return f"[JSON parse error: {exc}]\n\n" + data[:4096].decode("utf-8", errors="replace")

        if entry.rtype == "GFXV":
            name = _extract_gfxv_name(data[:4096]) or "(unknown)"
            lines = [
                f"Type: CRI Sofdec2 Video (.usm / CRID)",
                f"Internal filename: {name}",
                f"Size: {_format_size(entry.size)} ({entry.size} bytes)",
                f"Magic: {data[:16]!r}",
                "",
                f"ffplay available: {'yes' if self._ffplay_ok else 'no'}",
                f"ffmpeg available: {'yes' if self._ffmpeg_ok else 'no'}",
            ]
            if self._ffprobe_ok:
                tmp_hdr = data[: min(len(data), 1024 * 1024)]
                try:
                    proc = subprocess.run(
                        [
                            "ffprobe",
                            "-v",
                            "error",
                            "-show_entries",
                            "stream=index,codec_type,codec_name,width,height,sample_rate,channels",
                            "-of",
                            "default=noprint_wrappers=1",
                            "-",
                        ],
                        input=tmp_hdr,
                        capture_output=True,
                        timeout=5,
                    )
                    if proc.stdout:
                        lines.append("")
                        lines.append("=== Stream Info (ffprobe) ===")
                        lines.append(proc.stdout.decode("utf-8", errors="replace").strip())
                except Exception:
                    pass
            return "\n".join(lines)

        if entry.rtype == "WBNK":
            event_name, wems = _extract_wbnk_info(data)
            if event_name and not entry.hint:
                entry.hint = event_name
            lines = [
                f"Wwise SoundBank (.WBNK)",
                f"Event name: {event_name or '(none)'}",
                f"Embedded WEM entries (DIDX): {len(wems)}",
                "",
            ]
            if wems:
                lines.append("Index  WEM ID      Offset      Size")
                lines.append("-----  ----------  ----------  ----------")
                for idx, (wid, woff, wlen) in enumerate(wems[:500]):
                    lines.append(f"{idx:5d}  0x{wid:08X}  0x{woff:08X}  {_format_size(wlen)}")
                if len(wems) > 500:
                    lines.append(f"... ({len(wems) - 500} more)")
            lines.append("")
            lines.append("Note: audio decoding requires external vgmstream-cli / ww2ogg.")
            return "\n".join(lines)

        if entry.rtype == "WWFX":
            names = _extract_wwfx_names(data)
            if names and not entry.hint:
                entry.hint = names[0]
            return f"WWFX Event/Name Table ({len(names)} strings)\n\n" + "\n".join(names)

        if entry.rtype in ("LOCR", "LOCM"):
            return (
                f"Localization Resource ({entry.rtype}, {entry.size} bytes)\n"
                f"Raw header: {data[:64]!r}\n"
                f"Note: 17-byte entries in this build store locale flags/indices rather than inline text."
            )

        if entry.rtype == "ALOC":
            sig = "PhysXTRI collision mesh" if b"PhysXTRI" in data[:64] else "Binary physics/collision"
            return f"{sig} ({entry.size} bytes)\nHeader: {data[:64]!r}"

        if entry.rtype in ("TEMP", "TBLU", "UICB", "GIDX"):
            kind = "BIN1 serialized entity/blueprint" if data[:4] == b"BIN1" else "Binary template/table"
            return (
                f"{entry.rtype} — {kind} ({_format_size(entry.size)})\n"
                f"Direct dependencies: {len(entry.deps)}\n"
                f"Referenced by: {len(entry.rev_deps)}\n\n"
                + _format_strings_and_uuids(data, max_strings=250)
            )

        if entry.rtype == "GFXF":
            return (
                f"Scaleform GFX resource ({_format_size(entry.size)})\n"
                f"Header: {data[:32]!r}\n"
                f"Inspect printable strings in the 'Strings / UUIDs' tab."
            )

        if entry.rtype in ("TEXT", "TEXD"):
            return (
                f"Texture resource ({entry.rtype}, {_format_size(entry.size)})\n"
                f"Header: {data[:48]!r}\n\n"
                f"On-the-fly TEXT+TEXD -> DDS/PNG decoding is not implemented yet in v1."
            )

        if entry.rtype == "PRIM":
            return (
                f"3D Geometry Primitive ({_format_size(entry.size)})\n"
                f"Header: {data[:48]!r}\n\n"
                f"3D preview / mesh export is not implemented yet in v1."
            )

        return (
            f"Resource {entry.rid_hex}.{entry.rtype} ({_format_size(entry.size)})\n"
            f"Header: {data[:64]!r}\n\n"
            f"Use 'Strings / UUIDs', 'Hex', or 'Dependencies' tabs to inspect."
        )

    def _load_more_hex(self) -> None:
        if self.archive and self.current_entry:
            raw = self.archive.read_bytes(self.current_entry, 1024 * 1024)
            self.hex_edit.setPlainText(_hex_dump(raw))
            self.btn_load_full_hex.setVisible(False)

    def _extract_to_temp(self, entry: PackageEntry, suffix: str) -> Path:
        assert self.archive is not None
        fd, tmp_name = tempfile.mkstemp(suffix=suffix, prefix=f"{entry.rid_hex}_")
        os.close(fd)
        tmp_path = Path(tmp_name)
        self._temp_files.append(tmp_path)
        with self.archive.path.open("rb") as src, tmp_path.open("wb") as dst:
            src.seek(entry.offset)
            remaining = entry.size
            while remaining > 0:
                chunk = src.read(min(remaining, 1024 * 1024))
                if not chunk:
                    break
                dst.write(chunk)
                remaining -= len(chunk)
        return tmp_path

    def _play_gfxv(self) -> None:
        if not self.archive or not self.current_entry or not self._ffplay_ok:
            return
        entry = self.current_entry
        self.status_label.setText(f"Extracting {entry.hint or entry.rid_hex} to temp file for ffplay...")
        QApplication.processEvents()
        tmp_path = self._extract_to_temp(entry, ".usm")
        title = entry.hint or f"{entry.rid_hex}.GFXV"
        subprocess.Popen(["ffplay", "-autoexit", "-window_title", title, str(tmp_path)])
        self.status_label.setText(f"Playing {title} via ffplay")

    def _export_raw(self) -> None:
        if not self.archive or not self.current_entry:
            return
        entry = self.current_entry
        default_name = f"{entry.rid_hex}.{entry.rtype}"
        out_str, _ = QFileDialog.getSaveFileName(self, "Export Raw Resource", default_name)
        if not out_str:
            return
        out_path = Path(out_str)
        with self.archive.path.open("rb") as src, out_path.open("wb") as dst:
            src.seek(entry.offset)
            remaining = entry.size
            while remaining > 0:
                chunk = src.read(min(remaining, 1024 * 1024))
                if not chunk:
                    break
                dst.write(chunk)
                remaining -= len(chunk)
        self.status_label.setText(f"Exported raw: {out_path}")

    def _export_converted(self) -> None:
        if not self.archive or not self.current_entry:
            return
        entry = self.current_entry
        if entry.rtype in JSON_TYPES:
            out_str, _ = QFileDialog.getSaveFileName(
                self, "Export Pretty JSON", f"{entry.rid_hex}.json", "JSON (*.json)"
            )
            if not out_str:
                return
            data = self.archive.read_bytes(entry)
            parsed = json.loads(data.decode("utf-8", errors="replace"))
            Path(out_str).write_text(json.dumps(parsed, indent=2, ensure_ascii=False), encoding="utf-8")
            self.status_label.setText(f"Exported JSON: {out_str}")
            return

        if entry.rtype == "GFXV" and self._ffmpeg_ok:
            stem = Path(entry.hint).stem if entry.hint else entry.rid_hex
            out_str, _ = QFileDialog.getSaveFileName(
                self, "Export MP4", f"{stem}.mp4", "MP4 Video (*.mp4)"
            )
            if not out_str:
                return
            self.act_export_conv.setEnabled(False)
            self.btn_export_mp4.setEnabled(False)
            self.progress.setRange(0, 0)
            self.progress.setVisible(True)
            self.status_label.setText(f"Transcoding {stem}.mp4 via ffmpeg...")

            worker = ExportMediaWorker(self.archive, entry, Path(out_str))
            thread = QThread(self)
            worker.finished.connect(self._on_export_done, Qt.ConnectionType.QueuedConnection)
            worker.finished.connect(thread.quit)
            worker.failed.connect(self._on_export_failed, Qt.ConnectionType.QueuedConnection)
            worker.failed.connect(thread.quit)
            self._run_worker(thread, worker)

    @Slot(str)
    def _on_export_done(self, path_out: str) -> None:
        self.progress.setVisible(False)
        self.act_export_conv.setEnabled(True)
        self.btn_export_mp4.setEnabled(True)
        self.status_label.setText(f"Exported MP4: {path_out}")

    @Slot(str)
    def _on_export_failed(self, err: str) -> None:
        self.progress.setVisible(False)
        self.act_export_conv.setEnabled(True)
        self.btn_export_mp4.setEnabled(True)
        self.status_label.setText("Export failed")
        QMessageBox.critical(self, "ffmpeg export failed", err)

    def closeEvent(self, event: Any) -> None:
        for thread, worker in list(self._threads):
            if hasattr(worker, "cancel"):
                worker.cancel()
            thread.quit()
            thread.wait(2000)
        self._cleanup_temp_files()
        super().closeEvent(event)

    def _cleanup_temp_files(self) -> None:
        for p in self._temp_files:
            p.unlink(missing_ok=True)
        self._temp_files.clear()


def main() -> None:
    app = QApplication(sys.argv)
    _apply_dark_palette(app)
    initial = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    win = PackageViewerWindow(initial)
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
