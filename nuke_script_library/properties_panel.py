# -*- coding: utf-8 -*-
import os
import json
import time
import threading

try:
    from PySide6 import QtCore, QtGui, QtWidgets
    PYSIDE_VER = 6
except ImportError:
    from PySide2 import QtCore, QtGui, QtWidgets
    PYSIDE_VER = 2

try:
    import nuke
    import nukescripts
except Exception:
    nuke = None
    nukescripts = None

from . import config as cfg_mod
from . import nuke_ops
from . import cloud_sync

PANEL_ID = "com.vfxpipeline.NukeScriptLibraryFavorites"
PANEL_TITLE = "Script Library"


def _is_item_favorited(item, cfg):
    if not isinstance(item, dict):
        return False
    item_id = str(item.get("id") or "").strip()
    fav_ids = {str(x).strip() for x in (cfg.get("favorite_ids") or []) if str(x).strip()}
    unfav_ids = {str(x).strip() for x in (cfg.get("unfavorited_ids") or []) if str(x).strip()}
    if item_id:
        if item_id in unfav_ids:
            return False
        if item_id in fav_ids:
            return True
    sk = item.get("_source_key") or item.get("_source") or "local"
    if sk in ("local", "local_2"):
        return bool(item.get("favorite", False))
    return False


def _resolve_file_path(item, rel_field, subdir, cfg):
    rel_val = str(item.get(rel_field, "")).strip()
    if not rel_val:
        return ""
    if os.path.isabs(rel_val) and os.path.isfile(rel_val):
        return rel_val

    candidates = []
    src_dir = str(item.get("_source_dir") or item.get("_base_dir") or "").strip()
    if src_dir:
        candidates.append(os.path.join(src_dir, rel_val))
        candidates.append(os.path.join(src_dir, subdir, os.path.basename(rel_val)))

    sk = item.get("_source_key") or item.get("_source") or "local"
    if sk == "local_2":
        lib2 = str(cfg.get("library_dir_2", "")).strip()
        if lib2:
            candidates.append(os.path.join(lib2, rel_val))
            candidates.append(os.path.join(lib2, subdir, os.path.basename(rel_val)))
    elif sk == "local":
        lib1 = str(cfg.get("library_dir") or cfg_mod.get_default_library_dir()).strip()
        if lib1:
            candidates.append(os.path.join(lib1, rel_val))
            candidates.append(os.path.join(lib1, subdir, os.path.basename(rel_val)))

    for p in candidates:
        if p and os.path.isfile(p):
            return p
    return ""


def _make_python_badge_pixmap(w=64, h=64):
    pix = QtGui.QPixmap(w, h)
    pix.fill(QtCore.Qt.transparent)
    p = QtGui.QPainter(pix)
    p.setRenderHint(QtGui.QPainter.Antialiasing)
    rect = QtCore.QRectF(2, 2, w - 4, h - 4)
    grad = QtGui.QLinearGradient(0, 0, w, h)
    grad.setColorAt(0.0, QtGui.QColor("#2563eb"))
    grad.setColorAt(1.0, QtGui.QColor("#1d4ed8"))
    p.setBrush(grad)
    p.setPen(QtGui.QPen(QtGui.QColor("#facc15"), max(1.5, w * 0.03)))
    p.drawRoundedRect(rect, w * 0.18, h * 0.18)

    p.setPen(QtGui.QColor("#fef08a"))
    f = QtGui.QFont("Consolas", max(8, int(h * 0.34)))
    f.setBold(True)
    p.setFont(f)
    p.drawText(rect, QtCore.Qt.AlignCenter, "PY")
    p.end()
    return pix


class ScriptLibraryFavoritesPanel(QtWidgets.QWidget):
    items_loaded_signal = QtCore.Signal(str) if PYSIDE_VER == 6 else QtCore.pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        if hasattr(nuke_ops, "install_dag_tracker"):
            nuke_ops.install_dag_tracker()
        self.cfg = cfg_mod.load_config()
        self.view_mode = self.cfg.get("props_view_mode", "table")
        self.all_items = []
        self.displayed_items = []
        self.items_loaded_signal.connect(self._on_items_loaded)
        self._build_ui()
        self.refresh_items(use_cache=True)

    def _build_ui(self):
        main_layout = QtWidgets.QVBoxLayout(self)
        main_layout.setContentsMargins(6, 6, 6, 6)
        main_layout.setSpacing(6)

        # Top toolbar
        top_row = QtWidgets.QHBoxLayout()
        top_row.setSpacing(4)

        self.btn_add_nodes = QtWidgets.QPushButton("+ Add Selected Nodes")
        self.btn_add_nodes.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_add_nodes.setToolTip("Save currently selected Nuke nodes to library")
        self.btn_add_nodes.setStyleSheet(
            "QPushButton { background-color: #2f5d3e; color: #ffffff; font-weight: bold; "
            "border: 1px solid #3f7d53; border-radius: 4px; padding: 4px 8px; }"
            "QPushButton:hover { background-color: #3b754e; }"
        )
        self.btn_add_nodes.clicked.connect(self.on_add_selected_nodes)
        top_row.addWidget(self.btn_add_nodes, 1)

        self.btn_refresh = QtWidgets.QPushButton("🔄")
        self.btn_refresh.setFixedSize(28, 26)
        self.btn_refresh.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_refresh.setToolTip("Refresh list and reload scripts from active sources")
        self.btn_refresh.setStyleSheet(
            "QPushButton { background-color: #2a2d32; border: 1px solid #454a52; border-radius: 4px; font-size: 13px; }"
            "QPushButton:hover { background-color: #1f4f7a; border: 1px solid #4da6ff; }"
            "QPushButton:pressed { background-color: #163a5c; }"
        )
        self.btn_refresh.clicked.connect(lambda: self.refresh_items(use_cache=False))
        top_row.addWidget(self.btn_refresh)

        self.btn_open_lib = QtWidgets.QPushButton("Library")
        self.btn_open_lib.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_open_lib.setToolTip("Open full Script Library window (Alt+L)")
        self.btn_open_lib.setStyleSheet(
            "QPushButton { background-color: #32363d; color: #e6e6e6; "
            "border: 1px solid #4a505a; border-radius: 4px; padding: 4px 8px; }"
            "QPushButton:hover { background-color: #404650; }"
        )
        self.btn_open_lib.clicked.connect(self.on_open_full_library)
        top_row.addWidget(self.btn_open_lib)

        main_layout.addLayout(top_row)

        # Second row: Search + Favorites checkbox + View Mode
        filter_row = QtWidgets.QHBoxLayout()
        filter_row.setSpacing(4)

        self.ed_search = QtWidgets.QLineEdit()
        self.ed_search.setClearButtonEnabled(True)
        self.ed_search.setPlaceholderText("Search title, tags, description...")
        self.ed_search.textChanged.connect(self._apply_filter_and_render)
        filter_row.addWidget(self.ed_search, 1)

        self.chk_only_fav = QtWidgets.QCheckBox("★ Favorites")
        self.chk_only_fav.setChecked(bool(self.cfg.get("props_only_fav", False)))
        self.chk_only_fav.toggled.connect(self._on_only_fav_toggled)
        filter_row.addWidget(self.chk_only_fav)

        self.cmb_view = QtWidgets.QComboBox()
        self.cmb_view.addItem("Table", "table")
        self.cmb_view.addItem("Large Icons", "large")
        self.cmb_view.addItem("Regular Icons", "medium")
        idx = self.cmb_view.findData(self.view_mode)
        if idx >= 0:
            self.cmb_view.setCurrentIndex(idx)
        self.cmb_view.currentIndexChanged.connect(self.on_view_mode_changed)
        filter_row.addWidget(self.cmb_view)

        main_layout.addLayout(filter_row)

        # Stack for Table vs Icon List
        self.stack = QtWidgets.QStackedWidget()

        # Page 0: Table (2 columns: Star + Title only)
        self.table = QtWidgets.QTableWidget(0, 2)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setShowGrid(True)
        self.table.setHorizontalHeaderLabels(["★", "Title (2x click insert)"])
        self.table.setColumnWidth(0, 28)
        self.table.cellClicked.connect(self.on_table_cell_clicked)
        self.table.cellDoubleClicked.connect(self.on_table_cell_double_clicked)
        self.stack.addWidget(self.table)

        # Page 1: Icons (Title only)
        self.icon_list = QtWidgets.QListWidget()
        self.icon_list.setViewMode(QtWidgets.QListView.IconMode)
        self.icon_list.setResizeMode(QtWidgets.QListView.Adjust)
        self.icon_list.setMovement(QtWidgets.QListView.Static)
        self.icon_list.setWordWrap(True)
        self.icon_list.setSpacing(6)
        self.icon_list.itemDoubleClicked.connect(self.on_icon_item_double_clicked)
        self.stack.addWidget(self.icon_list)

        main_layout.addWidget(self.stack, 1)

        # Bottom status & About button
        bottom_row = QtWidgets.QHBoxLayout()
        bottom_row.setSpacing(6)

        self.lbl_status = QtWidgets.QLabel("Ready")
        self.lbl_status.setStyleSheet("color: #9aa0a6; font-size: 11px;")
        bottom_row.addWidget(self.lbl_status, 1)

        self.btn_about = QtWidgets.QPushButton("About")
        self.btn_about.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_about.setToolTip("About & Support the Author")
        self.btn_about.setStyleSheet(
            "QPushButton { background-color: #d97706; color: #ffffff; font-weight: bold; "
            "border: 1px solid #f59e0b; border-radius: 4px; padding: 3px 12px; font-size: 11px; }"
            "QPushButton:hover { background-color: #f59e0b; border-color: #fbbf24; }"
            "QPushButton:pressed { background-color: #b45309; }"
        )
        self.btn_about.clicked.connect(self.on_open_about)
        bottom_row.addWidget(self.btn_about)

        main_layout.addLayout(bottom_row)

    def _on_only_fav_toggled(self, checked):
        self.cfg = cfg_mod.load_config()
        self.cfg["props_only_fav"] = bool(checked)
        cfg_mod.save_config(self.cfg)
        self._apply_filter_and_render()

    def on_view_mode_changed(self):
        self.view_mode = self.cmb_view.currentData() or "table"
        self.cfg = cfg_mod.load_config()
        self.cfg["props_view_mode"] = self.view_mode
        cfg_mod.save_config(self.cfg)
        self._apply_filter_and_render()

    def on_open_full_library(self):
        from . import show_library_window
        show_library_window()

    def on_open_about(self):
        from . import ui
        dlg = ui.AboutDialog(lang="en", parent=self)
        dlg.exec_()

    def on_add_selected_nodes(self):
        nodes = []
        if nuke is not None:
            try:
                nodes = nuke.selectedNodes()
            except Exception:
                nodes = []
        if not nodes:
            QtWidgets.QMessageBox.information(
                self,
                "Nuke Script Library",
                "Please select nodes in the Nuke Node Graph first.",
            )
            return

        from . import ui
        self.cfg = cfg_mod.load_config()
        existing_tags = set()
        for it in self.all_items:
            t = it.get("tags", [])
            if isinstance(t, list):
                existing_tags.update([str(x).strip() for x in t if str(x).strip()])
            elif isinstance(t, str):
                existing_tags.update([x.strip() for x in t.split(",") if x.strip()])

        dlg = ui.AddItemDialog(
            mode="nodes",
            cfg=self.cfg,
            lang="en",
            existing_tags=sorted(existing_tags),
            parent=self,
        )
        if dlg.exec_() != QtWidgets.QDialog.Accepted or not dlg.result_data:
            return

        res = dlg.result_data
        dest_dir, scripts_dir, thumbs_dir = cfg_mod.ensure_library_dirs(
            self.cfg.get("library_dir") or cfg_mod.get_default_library_dir()
        )
        item_id = f"item_{int(time.time() * 1000)}"
        nk_path = os.path.join(scripts_dir, f"{item_id}.nk")
        if hasattr(nuke_ops, "export_selected_nodes_nk"):
            nk_txt = nuke_ops.export_selected_nodes_nk()
            with open(nk_path, "w", encoding="utf-8") as f:
                f.write(nk_txt)
        elif nuke is not None:
            nuke.nodeCopy(nk_path)

        rel_thumb = ""
        th_path = os.path.join(thumbs_dir, f"{item_id}.png")
        if hasattr(nuke_ops, "render_selected_nodes_thumbnail"):
            try:
                if nuke_ops.render_selected_nodes_thumbnail(th_path):
                    rel_thumb = f"{item_id}.png"
            except Exception:
                pass

        manifest = cfg_mod.load_manifest(dest_dir)
        items = manifest.get("items", [])
        items.append(
            {
                "id": item_id,
                "title": res.get("title") or "Untitled",
                "type": "nodes",
                "tags": list(res.get("tags") or []),
                "description": res.get("description") or "",
                "script_file": f"{item_id}.nk",
                "thumb_file": rel_thumb,
                "favorite": False,
            }
        )
        cfg_mod.save_manifest({"version": 2, "items": items}, dest_dir)
        self.refresh_items(use_cache=True)

    def _load_valid_local_items(self, lib_dir, source_key, cfg):
        if not lib_dir or not os.path.isdir(lib_dir):
            return []
        mpath = os.path.join(lib_dir, "manifest.json")
        if not os.path.isfile(mpath):
            return []
        manifest = cfg_mod.load_manifest(lib_dir)
        out = []
        for it in manifest.get("items", []):
            if not isinstance(it, dict):
                continue
            rec = dict(it)
            rec["_source_key"] = source_key
            rec["_source_dir"] = lib_dir
            sf = str(rec.get("script_file") or "").strip()
            if sf:
                full_sf = sf if os.path.isabs(sf) else os.path.join(lib_dir, sf)
                alt_sf = os.path.join(lib_dir, "scripts", os.path.basename(sf))
                if not os.path.isfile(full_sf) and not os.path.isfile(alt_sf):
                    continue
            rec["favorite"] = _is_item_favorited(rec, cfg)
            out.append(rec)
        return out

    def refresh_items(self, use_cache=True):
        self.cfg = cfg_mod.load_config()
        self.lbl_status.setText("Loading scripts...")

        def worker():
            cfg = cfg_mod.load_config()
            enabled = cfg.get("enabled_sources")
            if isinstance(enabled, list):
                active_sources = set(enabled)
            else:
                active_sources = {"local"}

            collected = []

            if "local" in active_sources:
                lib1 = cfg.get("library_dir") or cfg_mod.get_default_library_dir()
                collected.extend(self._load_valid_local_items(lib1, "local", cfg))

            if "local_2" in active_sources:
                lib2 = str(cfg.get("library_dir_2", "")).strip()
                if lib2 and os.path.isdir(lib2):
                    collected.extend(self._load_valid_local_items(lib2, "local_2", cfg))

            px = str(cfg.get("proxy") or cfg.get("proxy_url") or "").strip()
            cloud_specs = [
                ("yandex_link_1", str(cfg.get("yandex_public_url", "")).strip(), getattr(cloud_sync, "yandex_public_fetch_to_temp", None)),
                ("yandex_link_2", str(cfg.get("yandex_public_url_2", "")).strip(), getattr(cloud_sync, "yandex_public_fetch_to_temp", None)),
                ("google_link_1", str(cfg.get("google_public_url", "")).strip(), getattr(cloud_sync, "google_public_fetch_to_temp", None)),
                ("google_link_2", str(cfg.get("google_public_url_2", "")).strip(), getattr(cloud_sync, "google_public_fetch_to_temp", None)),
            ]
            for skey, url, fn in cloud_specs:
                if skey not in active_sources or not url or fn is None:
                    continue
                try:
                    import inspect
                    sig = inspect.signature(fn)
                    kwargs = {}
                    if "use_cache" in sig.parameters:
                        kwargs["use_cache"] = use_cache
                    if "proxy_url" in sig.parameters:
                        kwargs["proxy_url"] = px
                    elif "proxy" in sig.parameters:
                        kwargs["proxy"] = px
                    res = fn(url, **kwargs)
                    if isinstance(res, tuple) and len(res) >= 2:
                        tmp_dir, manifest = res[0], res[1]
                        if isinstance(manifest, dict):
                            for it in manifest.get("items", []):
                                if not isinstance(it, dict):
                                    continue
                                rec = dict(it)
                                rec["_source_key"] = skey
                                rec["_source_dir"] = tmp_dir
                                rec["favorite"] = _is_item_favorited(rec, cfg)
                                collected.append(rec)
                except Exception:
                    pass

            self.items_loaded_signal.emit(json.dumps(collected, ensure_ascii=False))

        threading.Thread(target=worker, daemon=True).start()

    def _on_items_loaded(self, payload_json):
        try:
            self.all_items = json.loads(payload_json)
        except Exception:
            self.all_items = []
        self._apply_filter_and_render()

    def _apply_filter_and_render(self):
        q = self.ed_search.text().strip().lower()
        only_fav = bool(self.chk_only_fav.isChecked())

        pool = [it for it in self.all_items if not only_fav or it.get("favorite")]
        if q:
            filtered = []
            for it in pool:
                title = str(it.get("title", "")).lower()
                desc = str(it.get("description", "")).lower()
                tags = it.get("tags", [])
                tags_str = " ".join(tags).lower() if isinstance(tags, list) else str(tags).lower()
                if q in title or q in tags_str or q in desc:
                    filtered.append(it)
            pool = filtered

        self.displayed_items = pool

        if self.view_mode == "table":
            self.stack.setCurrentIndex(0)
            self._render_table()
        else:
            self.stack.setCurrentIndex(1)
            self._render_icons()

        label = "Favorites" if only_fav else "Scripts"
        self.lbl_status.setText(f"{label}: {len(self.displayed_items)}")

    def _render_table(self):
        self.table.setRowCount(0)
        for row_idx, item in enumerate(self.displayed_items):
            self.table.insertRow(row_idx)
            is_py = (str(item.get("type") or "").lower() == "python")
            star_item = QtWidgets.QTableWidgetItem("★" if item.get("favorite") else "☆")
            star_item.setTextAlignment(QtCore.Qt.AlignCenter)
            star_item.setForeground(QtGui.QColor("#f5c542" if item.get("favorite") else "#777777"))

            py_prefix = "🐍 " if is_py else ""
            title_item = QtWidgets.QTableWidgetItem(f"{py_prefix}{item.get('title', '')}")
            title_item.setData(QtCore.Qt.UserRole, row_idx)
            if is_py:
                title_item.setForeground(QtGui.QColor("#7ec8ff"))

            self.table.setItem(row_idx, 0, star_item)
            self.table.setItem(row_idx, 1, title_item)

    def _render_icons(self):
        self.icon_list.clear()
        is_large = self.view_mode == "large"
        icon_w, icon_h = (132, 92) if is_large else (84, 58)
        grid_w, grid_h = (146, 114) if is_large else (98, 80)
        self.icon_list.setIconSize(QtCore.QSize(icon_w, icon_h))
        self.icon_list.setGridSize(QtCore.QSize(grid_w, grid_h))

        for idx, item in enumerate(self.displayed_items):
            is_py = (str(item.get("type") or "").lower() == "python")
            th_path = _resolve_file_path(item, "thumb_file", "thumbs", self.cfg)
            if th_path and os.path.isfile(th_path):
                pm = QtGui.QPixmap(th_path).scaled(
                    icon_w, icon_h, QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation
                )
                icon = QtGui.QIcon(pm)
            elif is_py:
                icon = QtGui.QIcon(_make_python_badge_pixmap(icon_w, icon_h))
            else:
                pm = QtGui.QPixmap(icon_w, icon_h)
                pm.fill(QtGui.QColor("#2b2e33"))
                icon = QtGui.QIcon(pm)

            star_prefix = "★ " if item.get("favorite") else ""
            py_prefix = "🐍 " if is_py else ""
            label = f"{star_prefix}{py_prefix}{item.get('title', '')}"
            lwi = QtWidgets.QListWidgetItem(icon, label)
            lwi.setData(QtCore.Qt.UserRole, idx)
            lwi.setToolTip(str(item.get("description", "")) or str(item.get("title", "")))
            self.icon_list.addItem(lwi)

    def on_table_cell_clicked(self, row, col):
        if col == 0 and 0 <= row < len(self.displayed_items):
            self._toggle_favorite(self.displayed_items[row])

    def on_table_cell_double_clicked(self, row, col):
        if col != 0 and 0 <= row < len(self.displayed_items):
            self._insert_item_to_nuke(self.displayed_items[row])

    def on_icon_item_double_clicked(self, lwi):
        row = self.icon_list.row(lwi)
        if 0 <= row < len(self.displayed_items):
            self._insert_item_to_nuke(self.displayed_items[row])

    def _toggle_favorite(self, item):
        item_id = str(item.get("id") or "").strip()
        if not item_id:
            return
        new_state = not bool(item.get("favorite"))

        cfg = cfg_mod.load_config()
        fav_ids = [str(x).strip() for x in (cfg.get("favorite_ids") or []) if str(x).strip()]
        unfav_ids = [str(x).strip() for x in (cfg.get("unfavorited_ids") or []) if str(x).strip()]

        if new_state:
            if item_id not in fav_ids:
                fav_ids.append(item_id)
            if item_id in unfav_ids:
                unfav_ids.remove(item_id)
        else:
            if item_id in fav_ids:
                fav_ids.remove(item_id)
            if item_id not in unfav_ids:
                unfav_ids.append(item_id)

        cfg["favorite_ids"] = fav_ids
        cfg["unfavorited_ids"] = unfav_ids
        cfg_mod.save_config(cfg)
        self.cfg = cfg

        item["favorite"] = new_state
        for rec in self.all_items:
            if isinstance(rec, dict) and str(rec.get("id") or "").strip() == item_id:
                rec["favorite"] = new_state
        for rec in self.displayed_items:
            if isinstance(rec, dict) and str(rec.get("id") or "").strip() == item_id:
                rec["favorite"] = new_state

        sk = item.get("_source_key") or "local"
        if sk in ("local", "local_2"):
            ldir = item.get("_source_dir") or (
                cfg.get("library_dir_2") if sk == "local_2" else (cfg.get("library_dir") or cfg_mod.get_default_library_dir())
            )
            if ldir and os.path.isfile(os.path.join(ldir, "manifest.json")):
                manifest = cfg_mod.load_manifest(ldir)
                for rec in manifest.get("items", []):
                    if str(rec.get("id") or "").strip() == item_id:
                        rec["favorite"] = new_state
                cfg_mod.save_manifest(manifest, ldir)

        self._apply_filter_and_render()

    def _insert_item_to_nuke(self, item):
        script_path = _resolve_file_path(item, "script_file", "scripts", self.cfg)
        if not script_path or not os.path.isfile(script_path):
            QtWidgets.QMessageBox.warning(
                self,
                "Insert Error",
                f"Script file not found:\n{item.get('script_file', '')}",
            )
            return
        try:
            itype = str(item.get("type") or "nodes").lower()
            if hasattr(nuke_ops, "insert_library_item"):
                nuke_ops.insert_library_item(script_path, item_type=itype)
            else:
                with open(script_path, "r", encoding="utf-8", errors="replace") as f:
                    content = f.read()
                if itype == "python":
                    exec(compile(content, script_path, "exec"), {"__name__": "__main__", "nuke": nuke})
                elif nuke is not None:
                    nuke.nodePaste(script_path)

            self.lbl_status.setText(f"Inserted: {item.get('title', '')}")
        except Exception as e:
            QtWidgets.QMessageBox.critical(self, "Insert Error", str(e))


def register_favorites_panel():
    if nukescripts is None:
        return
    try:
        nukescripts.panels.registerWidgetAsPanel(
            "nuke_script_library.properties_panel.ScriptLibraryFavoritesPanel",
            PANEL_TITLE,
            PANEL_ID,
        )
    except Exception:
        pass
