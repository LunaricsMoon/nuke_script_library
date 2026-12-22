# -*- coding: utf-8 -*-
import os
import sys
import json
import time
import shutil
import copy
import urllib.request
import urllib.error
import urllib.parse
import threading
import traceback

try:
    import nuke
except Exception:
    nuke = None

try:
    from PySide6 import QtCore, QtGui, QtWidgets
    PYSIDE_VER = 6
except ImportError:
    from PySide2 import QtCore, QtGui, QtWidgets
    PYSIDE_VER = 2

from . import config as cfg_mod
from . import nuke_ops
from . import cloud_sync
from . import i18n as i18n_mod


def tr(lang, key, fallback=""):
    try:
        res = i18n_mod.tr(key, lang)
    except TypeError:
        res = i18n_mod.tr(lang, key)
    if (not res or res == key) and fallback:
        return fallback
    return res


def _get_supported_languages():
    if hasattr(i18n_mod, "get_supported_languages"):
        return i18n_mod.get_supported_languages()
    langs = getattr(i18n_mod, "LANGUAGES", {"en": {}, "ru": {}})
    return list(langs.keys())


def _get_language_display_name(code):
    if hasattr(i18n_mod, "get_language_display_name"):
        return i18n_mod.get_language_display_name(code)
    names = getattr(i18n_mod, "LANG_NAMES", {"en": "English", "ru": "Русский"})
    return names.get(code, code.upper())


def _normalize_dir_path(val):
    if isinstance(val, (tuple, list)):
        return str(val[0]) if val else ""
    return str(val or "")


def _get_nuke_main_window():
    app = QtWidgets.QApplication.instance()
    if app is None:
        return None
    for w in app.topLevelWidgets():
        if w.objectName() == "Foundry::UI::DockMainWindow" or "Nuke" in w.windowTitle():
            return w
    return app.activeWindow()


SOURCE_META = {
    "local":         {"icon": "💻", "default_name": "Local",    "color": "#52C41A", "is_local": True,  "cfg_name_key": "local_1_name"},
    "local_2":       {"icon": "💻", "default_name": "Local 2",  "color": "#389E0D", "is_local": True,  "cfg_name_key": "local_2_name"},
    "yandex_link_1": {"icon": "🟡", "default_name": "Yandex 1", "color": "#FAAD14", "is_local": False, "cfg_name_key": "yandex_link_1_name"},
    "yandex_link_2": {"icon": "🟡", "default_name": "Yandex 2", "color": "#D48806", "is_local": False, "cfg_name_key": "yandex_link_2_name"},
    "google_link_1": {"icon": "🔵", "default_name": "Google 1", "color": "#1890FF", "is_local": False, "cfg_name_key": "google_link_1_name"},
    "google_link_2": {"icon": "🔵", "default_name": "Google 2", "color": "#096DD9", "is_local": False, "cfg_name_key": "google_link_2_name"},
}

SOURCE_ORDER = ["local", "local_2", "yandex_link_1", "yandex_link_2", "google_link_1", "google_link_2"]


def get_source_display_name(cfg, source_key):
    meta = SOURCE_META.get(source_key, {"default_name": source_key})
    if isinstance(cfg, dict):
        names = cfg.get("source_names", {})
        if isinstance(names, dict):
            custom = str(names.get(source_key, "")).strip()
            if custom:
                return custom
        cfg_k = meta.get("cfg_name_key", "")
        if cfg_k:
            custom2 = str(cfg.get(cfg_k, "")).strip()
            if custom2:
                return custom2
    return meta.get("default_name", source_key)


def get_source_badge_text(cfg, source_key):
    meta = SOURCE_META.get(source_key, {"icon": "📁", "default_name": source_key})
    return f"{meta.get('icon', '📁')} {get_source_display_name(cfg, source_key)}"


def make_source_icon(color_hex, size=12):
    pix = QtGui.QPixmap(size, size)
    pix.fill(QtCore.Qt.transparent)
    p = QtGui.QPainter(pix)
    p.setRenderHint(QtGui.QPainter.Antialiasing)
    p.setBrush(QtGui.QColor(color_hex))
    p.setPen(QtCore.Qt.NoPen)
    p.drawEllipse(1, 1, size - 2, size - 2)
    p.end()
    return QtGui.QIcon(pix)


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
    sk = item.get("_source") or item.get("_source_key") or "local"
    if sk in ("local", "local_2"):
        return bool(item.get("favorite", False))
    return False


class GraphGraphicsView(QtWidgets.QGraphicsView):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._scene = QtWidgets.QGraphicsScene(self)
        self.setScene(self._scene)
        self._pixmap_item = None
        self._empty_text_item = None
        self._current_scale = 1.0
        self._user_zoomed = False
        self.setRenderHint(QtGui.QPainter.Antialiasing, True)
        self.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, True)
        self.setDragMode(QtWidgets.QGraphicsView.ScrollHandDrag)
        self.setTransformationAnchor(QtWidgets.QGraphicsView.AnchorUnderMouse)
        self.setResizeAnchor(QtWidgets.QGraphicsView.AnchorViewCenter)
        self.setBackgroundBrush(QtGui.QColor("#1A1A1A"))
        self.setFrameShape(QtWidgets.QFrame.StyledPanel)

    def clear_image(self, message=""):
        self._scene.clear()
        self._pixmap_item = None
        self._empty_text_item = None
        self._current_scale = 1.0
        self._user_zoomed = False
        self.resetTransform()
        if message:
            self._empty_text_item = self._scene.addText(str(message))
            self._empty_text_item.setDefaultTextColor(QtGui.QColor("#888888"))

    def load_image(self, image_path):
        self.clear_image()
        if not image_path or not os.path.isfile(image_path):
            return False
        pix = QtGui.QPixmap(image_path)
        if pix.isNull():
            return False
        self._pixmap_item = self._scene.addPixmap(pix)
        self._pixmap_item.setTransformationMode(QtCore.Qt.SmoothTransformation)
        self._scene.setSceneRect(QtCore.QRectF(pix.rect()))
        self._user_zoomed = False
        self.fit_view()
        return True

    def fit_view(self):
        if self._pixmap_item is None:
            return
        self._user_zoomed = False
        self.resetTransform()
        rect = self._pixmap_item.boundingRect()
        if rect.width() > 0 and rect.height() > 0:
            self.fitInView(rect, QtCore.Qt.KeepAspectRatio)
            self._current_scale = self.transform().m11()

    def zoom_in(self):
        if self._pixmap_item is None:
            return
        if self._current_scale < 8.0:
            self._user_zoomed = True
            self.scale(1.25, 1.25)
            self._current_scale = self.transform().m11()

    def zoom_out(self):
        if self._pixmap_item is None:
            return
        if self._current_scale > 0.05:
            self._user_zoomed = True
            self.scale(0.8, 0.8)
            self._current_scale = self.transform().m11()

    def wheelEvent(self, event):
        if self._pixmap_item is None:
            super().wheelEvent(event)
            return
        delta = event.angleDelta().y() if PYSIDE_VER == 6 else event.delta()
        if delta > 0:
            self.zoom_in()
        elif delta < 0:
            self.zoom_out()
        event.accept()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._pixmap_item is not None and not self._user_zoomed:
            self.fit_view()


class GraphPreviewDialog(QtWidgets.QDialog):
    def __init__(self, title, image_path, lang="en", parent=None):
        super().__init__(parent)
        self.lang = lang
        hdr_title = "Node Graph Preview" if lang == "en" else "Предпросмотр схемы графа"
        self.setWindowTitle(f"{hdr_title}: {title}")
        self.resize(1100, 780)
        layout = QtWidgets.QVBoxLayout(self)
        top_bar = QtWidgets.QHBoxLayout()
        lbl = QtWidgets.QLabel(f"<b>{title}</b>")
        top_bar.addWidget(lbl)
        top_bar.addStretch()

        btn_zoom_out = QtWidgets.QPushButton("-")
        btn_zoom_out.setFixedWidth(34)
        btn_zoom_in = QtWidgets.QPushButton("+")
        btn_zoom_in.setFixedWidth(34)
        btn_fit = QtWidgets.QPushButton("Fit")
        btn_fit.setFixedWidth(52)
        btn_close = QtWidgets.QPushButton("Close" if lang == "en" else "Закрыть")

        top_bar.addWidget(btn_zoom_out)
        top_bar.addWidget(btn_zoom_in)
        top_bar.addWidget(btn_fit)
        top_bar.addWidget(btn_close)
        layout.addLayout(top_bar)

        self.view = GraphGraphicsView(self)
        layout.addWidget(self.view, 1)

        btn_zoom_out.clicked.connect(self.view.zoom_out)
        btn_zoom_in.clicked.connect(self.view.zoom_in)
        btn_fit.clicked.connect(self.view.fit_view)
        btn_close.clicked.connect(self.accept)

        self.view.load_image(image_path)
        QtCore.QTimer.singleShot(50, self.view.fit_view)
DEFAULT_COMP_TAGS = [
    "keying", "cleanup", "roto", "prep", "tracking",
    "2d-track", "3d-track", "camera", "projection", "cg",
    "aov", "multipass", "grading", "color", "glow",
    "grain", "lens-fx", "blur", "defocus", "deep",
    "particles", "gizmo", "template", "util", "python"
]

AI_DESC_LANGUAGES = [
    ("English", "English"),
    ("Russian", "Русский (Russian)"),
    ("Chinese (Simplified)", "中文 (Chinese)"),
    ("Spanish", "Español (Spanish)"),
    ("German", "Deutsch (German)"),
    ("French", "Français (French)"),
    ("Japanese", "日本語 (Japanese)"),
    ("Korean", "한국어 (Korean)"),
]


def _normalize_ai_chat_url(raw_url):
    url = (raw_url or "").strip().rstrip("/")
    if not url:
        return ""
    low = url.lower()
    if low.endswith("/chat/completions") or low.endswith("/completions"):
        return url
    if "/v1" in low or "/openai" in low or "groq.com" in low or "deepseek.com" in low or "mistral.ai" in low:
        return url + "/chat/completions"
    return url + "/v1/chat/completions"


class AddItemDialog(QtWidgets.QDialog):
    def __init__(self, mode="nodes", cfg=None, lang="en", existing_tags=None, edit_item=None, script_path=None, parent=None):
        super().__init__(parent)
        self.mode = mode
        self.cfg = cfg or cfg_mod.load_config()
        self.lang = "en"
        self.existing_tags = existing_tags or []
        self.edit_item = edit_item
        self.script_path = script_path
        self.result_data = None
        self._tag_buttons = {}
        self._syncing_tags = False

        self.setModal(True)
        is_py = (str(self.mode).lower() == "python")
        if self.edit_item:
            title_fallback = "Edit Python Script" if is_py else "Edit Item"
            title_key = "dlg_edit_title"
        else:
            title_fallback = "Add Python Script" if is_py else "Add Selected Nodes"
            title_key = "dlg_add_py_title" if is_py else "dlg_add_nodes_title"

        self.resize(640, 620 if is_py else 560)
        self.setWindowTitle(tr(self.lang, title_key, title_fallback))
        self._build_ui()
        if self.edit_item:
            self._populate_edit_data()
        self._sync_buttons_from_line()

    def _build_ui(self):
        layout = QtWidgets.QVBoxLayout(self)
        layout.setSpacing(10)

        form = QtWidgets.QFormLayout()
        form.setSpacing(8)

        self.ed_title = QtWidgets.QLineEdit()
        self.ed_title.setPlaceholderText("Enter script title...")
        form.addRow(tr(self.lang, "lbl_item_name", "Title:"), self.ed_title)

        self.ed_tags = QtWidgets.QLineEdit()
        self.ed_tags.setPlaceholderText("keying, cleanup, glow...")
        self.ed_tags.textChanged.connect(self._sync_buttons_from_line)
        form.addRow(tr(self.lang, "lbl_tags", "Tags:"), self.ed_tags)

        layout.addLayout(form)

        lbl_quick = QtWidgets.QLabel("Quick tags (click to toggle):")
        lbl_quick.setStyleSheet("color: #aaa; font-size: 11px;")
        layout.addWidget(lbl_quick)

        quick_widget = QtWidgets.QWidget()
        grid = QtWidgets.QGridLayout(quick_widget)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(5)

        merged_tags = []
        seen = set()
        for t in list(DEFAULT_COMP_TAGS) + list(self.existing_tags):
            tl = str(t).strip().lower()
            if tl and tl not in seen:
                seen.add(tl)
                merged_tags.append(tl)

        cols = 5
        for idx, tag_name in enumerate(merged_tags):
            btn = QtWidgets.QPushButton(tag_name)
            btn.setCheckable(True)
            btn.setCursor(QtCore.Qt.PointingHandCursor)
            btn.setStyleSheet(
                "QPushButton { background-color: #2b2b2b; color: #ddd; border: 1px solid #444; "
                "border-radius: 4px; padding: 4px 6px; font-size: 11px; }"
                "QPushButton:hover { border-color: #66aaff; }"
                "QPushButton:checked { background-color: #2d6cdf; color: #fff; border: 1px solid #66aaff; font-weight: bold; }"
            )
            btn.toggled.connect(lambda checked, t=tag_name: self._on_tag_button_clicked(t, bool(checked)))
            self._tag_buttons[tag_name] = btn
            grid.addWidget(btn, idx // cols, idx % cols)

        layout.addWidget(quick_widget)

        desc_hdr = QtWidgets.QHBoxLayout()
        desc_hdr.setSpacing(6)
        lbl_desc = QtWidgets.QLabel(tr(self.lang, "lbl_desc", "Description:"))
        desc_hdr.addWidget(lbl_desc)
        desc_hdr.addStretch()

        lbl_ai_lang = QtWidgets.QLabel("AI Language:")
        lbl_ai_lang.setStyleSheet("color: #cbd5e1; font-size: 11px;")
        desc_hdr.addWidget(lbl_ai_lang)

        self.cmb_ai_lang = QtWidgets.QComboBox()
        self.cmb_ai_lang.setMinimumWidth(145)
        self.cmb_ai_lang.setToolTip("Select target language for AI-generated description")
        for prompt_lang, label in AI_DESC_LANGUAGES:
            self.cmb_ai_lang.addItem(label, prompt_lang)

        saved_ai_lang = str(self.cfg.get("ai_desc_language") or "English").strip()
        idx_al = self.cmb_ai_lang.findData(saved_ai_lang)
        if idx_al >= 0:
            self.cmb_ai_lang.setCurrentIndex(idx_al)
        self.cmb_ai_lang.currentIndexChanged.connect(self._on_ai_lang_changed)
        desc_hdr.addWidget(self.cmb_ai_lang)

        self.btn_ai_desc = QtWidgets.QPushButton("✨ Generate AI Description")
        self.btn_ai_desc.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_ai_desc.setStyleSheet(
            "QPushButton { background-color: #3a2d5c; color: #eee; border: 1px solid #6c5ce7; "
            "border-radius: 4px; padding: 4px 10px; font-weight: bold; }"
            "QPushButton:hover { background-color: #4b3b75; }"
        )
        self.btn_ai_desc.clicked.connect(self.on_generate_ai_desc)
        desc_hdr.addWidget(self.btn_ai_desc)
        layout.addLayout(desc_hdr)

        self.ed_desc = QtWidgets.QPlainTextEdit()
        self.ed_desc.setPlaceholderText("Script or node graph description...")
        self.ed_desc.setMinimumHeight(85)
        layout.addWidget(self.ed_desc)

        is_python_mode = (
            str(self.mode).lower() == "python"
            or (isinstance(self.edit_item, dict) and str(self.edit_item.get("type", "")).lower() == "python")
        )
        if is_python_mode:
            py_hdr = QtWidgets.QHBoxLayout()
            lbl_py = QtWidgets.QLabel("🐍 Python Code (editable):")
            lbl_py.setStyleSheet("color: #60a5fa; font-weight: bold;")
            py_hdr.addWidget(lbl_py)
            py_hdr.addStretch()
            layout.addLayout(py_hdr)

            self.ed_code = QtWidgets.QPlainTextEdit()
            self.ed_code.setPlaceholderText("import nuke\n...")
            self.ed_code.setMinimumHeight(130)
            mono_font = QtGui.QFont("Consolas", 10)
            self.ed_code.setFont(mono_font)
            layout.addWidget(self.ed_code)
        else:
            self.ed_code = None

        btns = QtWidgets.QHBoxLayout()
        btns.addStretch()
        self.btn_cancel = QtWidgets.QPushButton(tr(self.lang, "btn_cancel", "Cancel"))
        self.btn_cancel.clicked.connect(self.reject)
        self.btn_save = QtWidgets.QPushButton(tr(self.lang, "btn_save", "Save"))
        self.btn_save.setStyleSheet(
            "QPushButton { background-color: #d97706; color: #fff; font-weight: bold; padding: 6px 18px; border-radius: 4px; }"
            "QPushButton:hover { background-color: #f59e0b; }"
        )
        self.btn_save.clicked.connect(self.on_save)
        btns.addWidget(self.btn_cancel)
        btns.addWidget(self.btn_save)
        layout.addLayout(btns)

    def _on_ai_lang_changed(self):
        chosen = self.cmb_ai_lang.currentData() or "English"
        self.cfg["ai_desc_language"] = chosen
        try:
            cfg_mod.save_config(self.cfg)
        except Exception:
            pass

    def _populate_edit_data(self):
        if not self.edit_item:
            return
        self.ed_title.setText(str(self.edit_item.get("title", "")))
        raw_tags = self.edit_item.get("tags", [])
        if isinstance(raw_tags, list):
            self.ed_tags.setText(", ".join(str(t).strip() for t in raw_tags if str(t).strip()))
        else:
            self.ed_tags.setText(str(raw_tags or ""))
        self.ed_desc.setPlainText(str(self.edit_item.get("description", "")))

        if self.ed_code is not None:
            loaded_code = ""
            if self.script_path and os.path.isfile(self.script_path):
                try:
                    with open(self.script_path, "r", encoding="utf-8", errors="replace") as f:
                        loaded_code = f.read()
                except Exception:
                    loaded_code = ""
            if not loaded_code and isinstance(self.edit_item, dict):
                loaded_code = str(self.edit_item.get("code", "") or "")
            self.ed_code.setPlainText(loaded_code)

    def _parse_tags_text(self, text):
        parts = [p.strip().lower() for p in (text or "").replace(";", ",").split(",")]
        res = []
        seen = set()
        for p in parts:
            if p and p not in seen:
                seen.add(p)
                res.append(p)
        return res

    def _on_tag_button_clicked(self, tag_name, checked):
        if self._syncing_tags:
            return
        self._syncing_tags = True
        try:
            current = self._parse_tags_text(self.ed_tags.text())
            if checked and tag_name not in current:
                current.append(tag_name)
            elif not checked and tag_name in current:
                current.remove(tag_name)
            self.ed_tags.setText(", ".join(current))
        finally:
            self._syncing_tags = False

    def _sync_buttons_from_line(self):
        if self._syncing_tags:
            return
        self._syncing_tags = True
        try:
            current = set(self._parse_tags_text(self.ed_tags.text()))
            for tag_name, btn in self._tag_buttons.items():
                btn.setChecked(tag_name in current)
        finally:
            self._syncing_tags = False

    def _collect_final_tags(self):
        tags = self._parse_tags_text(self.ed_tags.text())
        seen = set(tags)
        for tag_name, btn in self._tag_buttons.items():
            if btn.isChecked() and tag_name not in seen:
                seen.add(tag_name)
                tags.append(tag_name)
        return tags

    def _get_nodes_or_file_snippet(self):
        if self.ed_code is not None:
            txt = self.ed_code.toPlainText().strip()
            if txt:
                return txt[:6000]
        if self.script_path and os.path.isfile(self.script_path):
            try:
                with open(self.script_path, "r", encoding="utf-8", errors="ignore") as f:
                    content = f.read(6000).strip()
                if content:
                    return content
            except Exception:
                pass
        if nuke is not None:
            try:
                sel = nuke.selectedNodes()
                if sel:
                    lines = []
                    for n in sel[:40]:
                        lines.append(f"{n.Class()} (name={n.name()})")
                    return "Selected Nuke nodes:\n" + "\n".join(lines)
            except Exception:
                pass
        return ""

    def on_generate_ai_desc(self):
        snippet = self._get_nodes_or_file_snippet()
        if not snippet:
            QtWidgets.QMessageBox.warning(
                self,
                "AI Description",
                "No selected Nuke nodes and no script content found."
            )
            return

        fresh_cfg = cfg_mod.load_config()
        providers = fresh_cfg.get("providers") or fresh_cfg.get("ai_providers") or []
        sel_name = fresh_cfg.get("selected_provider", "")
        active = None
        for p in providers:
            if p.get("name") == sel_name and p.get("api_key", "").strip():
                active = p
                break
        if active is None:
            for p in providers:
                if p.get("api_key", "").strip() and p.get("url", "").strip():
                    active = p
                    break

        if not active:
            QtWidgets.QMessageBox.warning(
                self,
                "AI Settings",
                "Please configure API Key, URL, and Model in Settings -> AI API first."
            )
            return

        url = _normalize_ai_chat_url(active.get("url", ""))
        model = (active.get("model") or "").strip()
        api_key = (active.get("api_key") or "").strip()
        proxy_url = (fresh_cfg.get("proxy") or fresh_cfg.get("proxy_url") or "").strip()

        target_lang = self.cmb_ai_lang.currentData() or "English"
        sys_prompt = (
            f"You are a Foundry Nuke compositor assistant. Write a clear, concise 2-3 sentence description "
            f"strictly in {target_lang} explaining what this Nuke node setup or Python script does."
        )

        self.btn_ai_desc.setEnabled(False)
        old_txt = self.btn_ai_desc.text()
        self.btn_ai_desc.setText("⏳ Generating...")
        QtWidgets.QApplication.processEvents()

        try:
            payload = {
                "model": model,
                "messages": [
                    {"role": "system", "content": sys_prompt},
                    {"role": "user", "content": snippet},
                ],
                "temperature": 0.3,
                "max_tokens": 350,
            }
            data = json.dumps(payload).encode("utf-8")
            req = urllib.request.Request(
                url,
                data=data,
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {api_key}",
                    "User-Agent": "NukeScriptLibrary/2.4",
                },
                method="POST",
            )
            if proxy_url:
                opener = urllib.request.build_opener(
                    urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url})
                )
            else:
                opener = urllib.request.build_opener()

            with opener.open(req, timeout=30) as resp:
                raw = resp.read().decode("utf-8", errors="ignore")
            parsed = json.loads(raw)
            msg = parsed["choices"][0]["message"]
            answer = (msg.get("content") or msg.get("reasoning_content") or "").strip()
            if answer:
                self.ed_desc.setPlainText(answer)
        except urllib.error.HTTPError as he:
            err_body = ""
            try:
                err_body = he.read().decode("utf-8", errors="ignore")[:300]
            except Exception:
                pass
            prov_name = active.get("name", "")
            QtWidgets.QMessageBox.warning(
                self,
                "AI Error",
                f"HTTP Error {he.code}: {he.reason}\nProvider: {prov_name}\nURL: {url}\nModel: {model}\n{err_body}"
            )
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, "AI Error", f"{exc}\nURL: {url}")
        finally:
            self.btn_ai_desc.setText(old_txt)
            self.btn_ai_desc.setEnabled(True)

    def on_save(self):
        title = self.ed_title.text().strip()
        if not title:
            QtWidgets.QMessageBox.warning(self, "Warning", "Please enter a title!")
            return
        if self.ed_code is not None and not self.ed_code.toPlainText().strip():
            QtWidgets.QMessageBox.warning(self, "Warning", "Please enter Python code!")
            return
        tags = self._collect_final_tags()
        desc = self.ed_desc.toPlainText().strip()
        code = self.ed_code.toPlainText() if self.ed_code is not None else ""
        self.result_data = {
            "title": title,
            "tags": tags,
            "description": desc,
            "code": code,
        }
        self.accept()
class DuplicateConflictDialog(QtWidgets.QDialog):
    def __init__(self, title, lang="en", parent=None):
        super().__init__(parent)
        self.lang = lang
        self.choice = "skip"
        self.setModal(True)
        self.setWindowTitle("Duplicate Title")
        self.resize(420, 160)

        layout = QtWidgets.QVBoxLayout(self)
        msg = f"An item titled '{title}' already exists in the local library.\nWhat would you like to do?"
        lbl = QtWidgets.QLabel(msg)
        lbl.setWordWrap(True)
        layout.addWidget(lbl)

        btns = QtWidgets.QHBoxLayout()
        btn_replace = QtWidgets.QPushButton("Replace")
        btn_copy = QtWidgets.QPushButton("Keep Both (Rename)")
        btn_skip = QtWidgets.QPushButton("Skip")

        btn_replace.clicked.connect(lambda: self._pick("replace"))
        btn_copy.clicked.connect(lambda: self._pick("copy"))
        btn_skip.clicked.connect(lambda: self._pick("skip"))

        btns.addWidget(btn_replace)
        btns.addWidget(btn_copy)
        btns.addWidget(btn_skip)
        layout.addLayout(btns)

    def _pick(self, ch):
        self.choice = ch
        self.accept()


class AboutDialog(QtWidgets.QDialog):
    def __init__(self, lang="en", parent=None):
        super().__init__(parent)
        self.lang = lang
        self.setModal(True)
        self.setWindowTitle(tr(lang, "btn_about", "About"))
        self.resize(520, 370)

        layout = QtWidgets.QVBoxLayout(self)
        layout.setSpacing(10)

        info = getattr(cfg_mod, "AUTHOR_INFO", {})
        ver = info.get("version", "2.4.0")
        author = info.get("author", "Leonid Gaganov (Lunarics)")
        lic = info.get("license", "Apache-2.0")
        desc = info.get("description_en", "")
        author_bio = info.get("about_author_en", "")
        donate_url = info.get("donate_url", "https://boosty.to/lunarics/donate")
        boosty_url = info.get("boosty_url", "https://boosty.to/lunarics")
        github_url = info.get("github_url", "https://github.com/LunaricsMoon")
        tg_url = info.get("telegram_url", "https://t.me/Lunarics")
        tg_handle = info.get("telegram_handle", "@Lunarics")

        title_lbl = QtWidgets.QLabel(
            f"<span style='font-size:15px; font-weight:bold; color:#f59e0b;'>"
            f"Nuke Script & Node Graph Library</span> <span style='color:#9ca3af;'>v{ver} ({lic})</span>"
        )
        layout.addWidget(title_lbl)

        desc_lbl = QtWidgets.QLabel(desc)
        desc_lbl.setWordWrap(True)
        desc_lbl.setStyleSheet("color: #e5e7eb; font-size: 12px;")
        layout.addWidget(desc_lbl)

        author_box = QtWidgets.QFrame()
        author_box.setStyleSheet(
            "QFrame { background-color: #23272e; border: 1px solid #374151; border-radius: 6px; padding: 8px; }"
        )
        ab_layout = QtWidgets.QVBoxLayout(author_box)
        ab_layout.setSpacing(6)

        hdr_author = QtWidgets.QLabel(f"<b>Author:</b> {author}")
        hdr_author.setStyleSheet("border: none; color: #f3f4f6; font-size: 13px;")
        ab_layout.addWidget(hdr_author)

        bio_lbl = QtWidgets.QLabel(author_bio)
        bio_lbl.setWordWrap(True)
        bio_lbl.setStyleSheet("border: none; color: #cbd5e1; font-size: 12px;")
        ab_layout.addWidget(bio_lbl)

        links_lbl = QtWidgets.QLabel(
            f"GitHub: <a style='color:#a78bfa;' href='{github_url}'>LunaricsMoon</a> &nbsp;|&nbsp; "
            f"Telegram: <a style='color:#38bdf8;' href='{tg_url}'>{tg_handle}</a> &nbsp;|&nbsp; "
            f"Boosty: <a style='color:#60a5fa;' href='{boosty_url}'>boosty.to/lunarics</a>"
        )
        links_lbl.setOpenExternalLinks(True)
        links_lbl.setStyleSheet("border: none; font-size: 11px;")
        ab_layout.addWidget(links_lbl)

        layout.addWidget(author_box)

        shortcut_lbl = QtWidgets.QLabel("Window Shortcut: <b>Alt+L</b>")
        shortcut_lbl.setStyleSheet("color: #9ca3af; font-size: 11px;")
        layout.addWidget(shortcut_lbl)

        layout.addStretch()

        bottom_row = QtWidgets.QHBoxLayout()
        btn_tip = QtWidgets.QPushButton("☕ Tip the Author (Boosty)")
        btn_tip.setCursor(QtCore.Qt.PointingHandCursor)
        btn_tip.setStyleSheet(
            "QPushButton { background-color: #d97706; color: #ffffff; font-weight: bold; "
            "padding: 7px 14px; border-radius: 5px; }"
            "QPushButton:hover { background-color: #f59e0b; }"
        )
        btn_tip.clicked.connect(lambda: QtGui.QDesktopServices.openUrl(QtCore.QUrl(donate_url)))
        bottom_row.addWidget(btn_tip)

        bottom_row.addStretch()
        btn_ok = QtWidgets.QPushButton("OK")
        btn_ok.setMinimumWidth(80)
        btn_ok.clicked.connect(self.accept)
        bottom_row.addWidget(btn_ok)
        layout.addLayout(bottom_row)


class SettingsDialog(QtWidgets.QDialog):
    def __init__(self, cfg, lang="en", parent=None):
        super().__init__(parent)
        self.cfg = copy.deepcopy(cfg or cfg_mod.load_config())
        self.lang = "en"
        self.setModal(True)
        self.setWindowTitle(tr(self.lang, "dlg_settings_title", "Settings & Cloud"))
        self.resize(740, 560)
        self._build_ui()

    def _build_ui(self):
        layout = QtWidgets.QVBoxLayout(self)
        tabs = QtWidgets.QTabWidget()

        tab_src = QtWidgets.QWidget()
        f_src = QtWidgets.QFormLayout(tab_src)
        f_src.setSpacing(8)

        self.ed_local1_name = QtWidgets.QLineEdit(self.cfg.get("local_1_name") or "Local")
        self.ed_local1_dir = QtWidgets.QLineEdit(self.cfg.get("library_dir", ""))
        btn_b1 = QtWidgets.QPushButton("...")
        btn_b1.setFixedWidth(32)
        btn_b1.clicked.connect(lambda: self._browse_dir(self.ed_local1_dir))
        row_d1 = QtWidgets.QHBoxLayout()
        row_d1.addWidget(self.ed_local1_dir)
        row_d1.addWidget(btn_b1)
        f_src.addRow("💻 Local 1 Name:", self.ed_local1_name)
        f_src.addRow("💻 Local 1 Folder:", row_d1)

        self.ed_local2_name = QtWidgets.QLineEdit(self.cfg.get("local_2_name") or "Local 2")
        self.ed_local2_dir = QtWidgets.QLineEdit(self.cfg.get("library_dir_2", ""))
        btn_b2 = QtWidgets.QPushButton("...")
        btn_b2.setFixedWidth(32)
        btn_b2.clicked.connect(lambda: self._browse_dir(self.ed_local2_dir))
        row_d2 = QtWidgets.QHBoxLayout()
        row_d2.addWidget(self.ed_local2_dir)
        row_d2.addWidget(btn_b2)
        f_src.addRow("💻 Local 2 Name:", self.ed_local2_name)
        f_src.addRow("💻 Local 2 Folder:", row_d2)

        self.ed_ya1_name = QtWidgets.QLineEdit(
            self.cfg.get("yandex_link_1_name") or self.cfg.get("yandex_1_name") or "Yandex 1"
        )
        self.ed_ya1_url = QtWidgets.QLineEdit(self.cfg.get("yandex_public_url", ""))
        f_src.addRow("🟡 Yandex 1 Name:", self.ed_ya1_name)
        f_src.addRow("🟡 Yandex 1 Public URL:", self.ed_ya1_url)

        self.ed_ya2_name = QtWidgets.QLineEdit(
            self.cfg.get("yandex_link_2_name") or self.cfg.get("yandex_2_name") or "Yandex 2"
        )
        self.ed_ya2_url = QtWidgets.QLineEdit(self.cfg.get("yandex_public_url_2", ""))
        f_src.addRow("🟡 Yandex 2 Name:", self.ed_ya2_name)
        f_src.addRow("🟡 Yandex 2 Public URL:", self.ed_ya2_url)

        self.ed_gd1_name = QtWidgets.QLineEdit(
            self.cfg.get("google_link_1_name") or self.cfg.get("google_1_name") or "Google 1"
        )
        self.ed_gd1_url = QtWidgets.QLineEdit(self.cfg.get("google_public_url", ""))
        f_src.addRow("🔵 Google 1 Name:", self.ed_gd1_name)
        f_src.addRow("🔵 Google 1 Public URL:", self.ed_gd1_url)

        self.ed_gd2_name = QtWidgets.QLineEdit(
            self.cfg.get("google_link_2_name") or self.cfg.get("google_2_name") or "Google 2"
        )
        self.ed_gd2_url = QtWidgets.QLineEdit(self.cfg.get("google_public_url_2", ""))
        f_src.addRow("🔵 Google 2 Name:", self.ed_gd2_name)
        f_src.addRow("🔵 Google 2 Public URL:", self.ed_gd2_url)

        self.ed_proxy = QtWidgets.QLineEdit(self.cfg.get("proxy") or self.cfg.get("proxy_url") or "")
        self.ed_proxy.setPlaceholderText("http://127.0.0.1:10808")
        f_src.addRow("🌐 Proxy URL (optional):", self.ed_proxy)

        tabs.addTab(tab_src, tr(self.lang, "tab_storage", "Sources & Cloud"))

        tab_ai = QtWidgets.QWidget()
        v_ai = QtWidgets.QVBoxLayout(tab_ai)
        f_ai = QtWidgets.QFormLayout()
        f_ai.setSpacing(8)

        self.cmb_provider = QtWidgets.QComboBox()
        self.ed_prov_name = QtWidgets.QLineEdit()
        self.ed_prov_url = QtWidgets.QLineEdit()
        self.ed_prov_model = QtWidgets.QLineEdit()
        self.ed_prov_key = QtWidgets.QLineEdit()
        self.ed_prov_key.setEchoMode(QtWidgets.QLineEdit.PasswordEchoOnEdit)

        f_ai.addRow("Active Provider:", self.cmb_provider)
        f_ai.addRow("Display Name:", self.ed_prov_name)
        f_ai.addRow("API URL:", self.ed_prov_url)
        f_ai.addRow("Model:", self.ed_prov_model)
        f_ai.addRow("API Key:", self.ed_prov_key)
        v_ai.addLayout(f_ai)

        prov_btns = QtWidgets.QHBoxLayout()
        self.btn_save_prov = QtWidgets.QPushButton("Update / Add Provider")
        self.btn_save_prov.clicked.connect(self._on_add_or_update_provider)

        self.btn_del_prov = QtWidgets.QPushButton("Delete Provider")
        self.btn_del_prov.setStyleSheet(
            "QPushButton { background-color: #7f1d1d; color: #fff; border: 1px solid #ef4444; padding: 5px 12px; border-radius: 4px; }"
            "QPushButton:hover { background-color: #991b1b; }"
        )
        self.btn_del_prov.clicked.connect(self._on_delete_provider)

        prov_btns.addWidget(self.btn_save_prov)
        prov_btns.addWidget(self.btn_del_prov)
        prov_btns.addStretch()
        v_ai.addLayout(prov_btns)
        v_ai.addStretch()

        tabs.addTab(tab_ai, tr(self.lang, "tab_ai", "AI API Settings"))
        layout.addWidget(tabs)

        provs_list = self.cfg.get("providers") or self.cfg.get("ai_providers") or []
        self.cfg["providers"] = provs_list
        self._reload_providers_combo(self.cfg.get("selected_provider", ""))
        self.cmb_provider.currentIndexChanged.connect(self._on_provider_changed)

        bottom = QtWidgets.QHBoxLayout()
        bottom.setSpacing(6)

        btn_export_clean = QtWidgets.QPushButton("📦 Export Default (.zip)")
        btn_export_clean.setCursor(QtCore.Qt.PointingHandCursor)
        btn_export_clean.setToolTip(
            "Export clean plugin ZIP archive without API keys, proxies, cloud URLs, or personal scripts"
        )
        btn_export_clean.setStyleSheet(
            "QPushButton { background-color: #1e3a5f; color: #e0f2fe; border: 1px solid #38bdf8; "
            "padding: 6px 10px; border-radius: 4px; font-weight: bold; }"
            "QPushButton:hover { background-color: #0369a1; }"
        )
        btn_export_clean.clicked.connect(self._on_export_clean_plugin)
        bottom.addWidget(btn_export_clean)

        btn_export_team = QtWidgets.QPushButton("🏢 Export With Settings (.zip)")
        btn_export_team.setCursor(QtCore.Qt.PointingHandCursor)
        btn_export_team.setToolTip(
            "WARNING: Exports plugin ZIP including ALL your settings, cloud links, proxy, and API keys (for internal team/studio deployment)"
        )
        btn_export_team.setStyleSheet(
            "QPushButton { background-color: #5b21b6; color: #f3e8ff; border: 1px solid #a855f7; "
            "padding: 6px 10px; border-radius: 4px; font-weight: bold; }"
            "QPushButton:hover { background-color: #6d28d9; }"
        )
        btn_export_team.clicked.connect(self._on_export_with_settings_plugin)
        bottom.addWidget(btn_export_team)

        bottom.addStretch()
        btn_cancel = QtWidgets.QPushButton(tr(self.lang, "btn_cancel", "Cancel"))
        btn_cancel.clicked.connect(self.reject)
        btn_save = QtWidgets.QPushButton(tr(self.lang, "btn_save_settings", "Save Settings"))
        btn_save.setStyleSheet(
            "QPushButton { background-color: #d97706; color: #fff; font-weight: bold; padding: 6px 16px; border-radius: 4px; }"
            "QPushButton:hover { background-color: #f59e0b; }"
        )
        btn_save.clicked.connect(self._on_save_all)
        bottom.addWidget(btn_cancel)
        bottom.addWidget(btn_save)
        layout.addLayout(bottom)

    def _collect_current_form_config(self):
        self._on_add_or_update_provider()
        out = copy.deepcopy(self.cfg)
        out["language"] = "en"
        out["local_1_name"] = self.ed_local1_name.text().strip() or "Local"
        out["library_dir"] = self.ed_local1_dir.text().strip()
        out["local_2_name"] = self.ed_local2_name.text().strip() or "Local 2"
        out["library_dir_2"] = self.ed_local2_dir.text().strip()

        ya1 = self.ed_ya1_name.text().strip() or "Yandex 1"
        ya2 = self.ed_ya2_name.text().strip() or "Yandex 2"
        gd1 = self.ed_gd1_name.text().strip() or "Google 1"
        gd2 = self.ed_gd2_name.text().strip() or "Google 2"

        out["yandex_link_1_name"] = ya1
        out["yandex_1_name"] = ya1
        out["yandex_public_url"] = self.ed_ya1_url.text().strip()

        out["yandex_link_2_name"] = ya2
        out["yandex_2_name"] = ya2
        out["yandex_public_url_2"] = self.ed_ya2_url.text().strip()

        out["google_link_1_name"] = gd1
        out["google_1_name"] = gd1
        out["google_public_url"] = self.ed_gd1_url.text().strip()

        out["google_link_2_name"] = gd2
        out["google_2_name"] = gd2
        out["google_public_url_2"] = self.ed_gd2_url.text().strip()

        px = self.ed_proxy.text().strip()
        out["proxy"] = px
        out["proxy_url"] = px
        return out

    def _get_apache_license_text(self):
        return (
            "Apache License, Version 2.0\n\n"
            "Copyright 2026 Leonid Gaganov (Lunarics)\n\n"
            "Licensed under the Apache License, Version 2.0 (the \"License\");\n"
            "you may not use this file except in compliance with the License.\n"
            "You may obtain a copy of the License at\n\n"
            "    http://www.apache.org/licenses/LICENSE-2.0\n\n"
            "Unless required by applicable law or agreed to in writing, software\n"
            "distributed under the License is distributed on an \"AS IS\" BASIS,\n"
            "WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.\n"
            "See the License for the specific language governing permissions and\n"
            "limitations under the License.\n"
        )

    def _on_export_clean_plugin(self):
        import zipfile
        target_dir = QtWidgets.QFileDialog.getExistingDirectory(
            self,
            "Select Folder for Clean Plugin ZIP",
            os.path.expanduser("~"),
        )
        if not target_dir:
            return

        pkg_dir = cfg_mod.get_package_dir() if hasattr(cfg_mod, "get_package_dir") else os.path.dirname(os.path.abspath(__file__))
        ver = getattr(cfg_mod, "AUTHOR_INFO", {}).get("version", "2.4.0")
        zip_name = f"nuke_script_library_v{ver}_clean.zip"
        zip_path = os.path.join(target_dir, zip_name)

        allowed_files = (
            "__init__.py",
            "config.py",
            "i18n.py",
            "nuke_ops.py",
            "cloud_sync.py",
            "ui.py",
            "properties_panel.py",
            "README.md",
            "LICENSE",
        )
        clean_manifest = json.dumps({"version": 2, "items": []}, ensure_ascii=False, indent=2)
        menu_snippet = (
            "# Add these lines to your ~/.nuke/menu.py:\n"
            "import nuke_script_library\n"
            "nuke_script_library.register_menu()\n"
        )

        try:
            exported_files = []
            with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for fname in allowed_files:
                    fpath = os.path.join(pkg_dir, fname)
                    if os.path.isfile(fpath):
                        zf.write(fpath, arcname=f"nuke_script_library/{fname}")
                        exported_files.append(fname)
                if "LICENSE" not in exported_files:
                    zf.writestr("nuke_script_library/LICENSE", self._get_apache_license_text())
                    exported_files.append("LICENSE")

                zf.writestr("nuke_script_library/library_data/manifest.json", clean_manifest)
                zf.writestr("nuke_script_library/library_data/scripts/.gitkeep", "")
                zf.writestr("nuke_script_library/library_data/thumbs/.gitkeep", "")
                zf.writestr("nuke_script_library/INSTALL_MENU_PY.txt", menu_snippet)

            msg = (
                f"Clean plugin archive created successfully:\n{zip_path}\n\n"
                f"Files included: {len(exported_files)}\n"
                f"All API keys, proxies, cloud links, and personal scripts were excluded."
            )
            QtWidgets.QMessageBox.information(self, "Export Default Plugin", msg)
        except Exception as exc:
            QtWidgets.QMessageBox.critical(self, "Export Error", str(exc))

    def _on_export_with_settings_plugin(self):
        import zipfile
        warn_msg = (
            "⚠️ SECURITY & PRIVACY WARNING!\n\n"
            "This export package will include ALL of your current settings and links:\n"
            "• Public cloud links (Yandex Disk & Google Drive URLs)\n"
            "• Custom source names and local folder paths\n"
            "• AI API keys, endpoints, and proxy settings\n"
            "• Favorites & local library items (if stored in the default plugin folder)\n\n"
            "Only share this archive inside your trusted studio or organization.\n"
            "Do NOT upload this archive to public GitHub repositories!\n\n"
            "Continue with full settings export?"
        )
        ans = QtWidgets.QMessageBox.warning(
            self,
            "Export With All Settings — Warning",
            warn_msg,
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
            QtWidgets.QMessageBox.No,
        )
        if ans != QtWidgets.QMessageBox.Yes:
            return

        target_dir = QtWidgets.QFileDialog.getExistingDirectory(
            self,
            "Select Folder for Studio/Team Plugin ZIP",
            os.path.expanduser("~"),
        )
        if not target_dir:
            return

        export_cfg = self._collect_current_form_config()
        pkg_dir = cfg_mod.get_package_dir() if hasattr(cfg_mod, "get_package_dir") else os.path.dirname(os.path.abspath(__file__))
        ver = getattr(cfg_mod, "AUTHOR_INFO", {}).get("version", "2.4.0")
        zip_name = f"nuke_script_library_v{ver}_with_settings.zip"
        zip_path = os.path.join(target_dir, zip_name)

        allowed_files = (
            "__init__.py",
            "config.py",
            "i18n.py",
            "nuke_ops.py",
            "cloud_sync.py",
            "ui.py",
            "properties_panel.py",
            "README.md",
            "LICENSE",
        )
        menu_snippet = (
            "# Studio / Team Installation:\n"
            "# 1. Copy 'nuke_script_library' folder into ~/.nuke/\n"
            "# 2. Copy 'nuke_script_library_config.json' directly into ~/.nuke/\n"
            "# 3. Add these lines to ~/.nuke/menu.py:\n"
            "import nuke_script_library\n"
            "nuke_script_library.register_menu()\n"
        )

        try:
            with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for fname in allowed_files:
                    fpath = os.path.join(pkg_dir, fname)
                    if os.path.isfile(fpath):
                        zf.write(fpath, arcname=f"nuke_script_library/{fname}")
                if not os.path.isfile(os.path.join(pkg_dir, "LICENSE")):
                    zf.writestr("nuke_script_library/LICENSE", self._get_apache_license_text())

                # Include default library_data contents if present
                def_lib = os.path.join(pkg_dir, "library_data")
                if os.path.isdir(def_lib):
                    for root, _dirs, files in os.walk(def_lib):
                        for fn in files:
                            full_p = os.path.join(root, fn)
                            rel_p = os.path.relpath(full_p, pkg_dir).replace("\\", "/")
                            zf.write(full_p, arcname=f"nuke_script_library/{rel_p}")
                else:
                    clean_manifest = json.dumps({"version": 2, "items": []}, ensure_ascii=False, indent=2)
                    zf.writestr("nuke_script_library/library_data/manifest.json", clean_manifest)
                    zf.writestr("nuke_script_library/library_data/scripts/.gitkeep", "")
                    zf.writestr("nuke_script_library/library_data/thumbs/.gitkeep", "")

                # Include full config JSON both at archive root (for ~/.nuke/) and inside package
                cfg_json = json.dumps(export_cfg, ensure_ascii=False, indent=2)
                zf.writestr("nuke_script_library_config.json", cfg_json)
                zf.writestr("nuke_script_library/nuke_script_library_config.json", cfg_json)
                zf.writestr("INSTALL_STUDIO_README.txt", menu_snippet)

            msg = (
                f"Studio archive with all settings created:\n{zip_path}\n\n"
                f"Included: plugin package + nuke_script_library_config.json (all cloud links, proxy, and API settings)."
            )
            QtWidgets.QMessageBox.information(self, "Export With Settings Complete", msg)
        except Exception as exc:
            QtWidgets.QMessageBox.critical(self, "Export Error", str(exc))

    def _browse_dir(self, line_edit):
        chosen = QtWidgets.QFileDialog.getExistingDirectory(self, "Select Folder", line_edit.text() or "")
        if chosen:
            line_edit.setText(chosen)

    def _reload_providers_combo(self, select_name=""):
        self.cmb_provider.blockSignals(True)
        self.cmb_provider.clear()
        provs = self.cfg.get("providers", [])
        idx_to_set = 0
        for i, p in enumerate(provs):
            name = p.get("name", f"Provider {i + 1}")
            self.cmb_provider.addItem(name)
            if name == select_name:
                idx_to_set = i
        self.cmb_provider.blockSignals(False)
        if provs:
            self.cmb_provider.setCurrentIndex(idx_to_set)
            self._on_provider_changed(idx_to_set)

    def _on_provider_changed(self, idx):
        provs = self.cfg.get("providers", [])
        if 0 <= idx < len(provs):
            p = provs[idx]
            self.ed_prov_name.setText(p.get("name", ""))
            self.ed_prov_url.setText(p.get("url", ""))
            self.ed_prov_model.setText(p.get("model", ""))
            self.ed_prov_key.setText(p.get("api_key", ""))

    def _on_add_or_update_provider(self):
        name = self.ed_prov_name.text().strip()
        if not name:
            return
        entry = {
            "name": name,
            "url": self.ed_prov_url.text().strip(),
            "model": self.ed_prov_model.text().strip(),
            "api_key": self.ed_prov_key.text().strip(),
        }
        provs = self.cfg.setdefault("providers", [])
        updated = False
        for i, p in enumerate(provs):
            if p.get("name") == name:
                provs[i] = entry
                updated = True
                break
        if not updated:
            provs.append(entry)
        self.cfg["ai_providers"] = provs
        self.cfg["selected_provider"] = name
        self._reload_providers_combo(name)

    def _on_delete_provider(self):
        provs = self.cfg.get("providers", [])
        if len(provs) <= 1:
            QtWidgets.QMessageBox.information(
                self,
                "AI Provider",
                "At least one provider must remain in the list."
            )
            return
        idx = self.cmb_provider.currentIndex()
        if 0 <= idx < len(provs):
            del provs[idx]
            next_name = provs[0].get("name", "")
            self.cfg["ai_providers"] = provs
            self.cfg["selected_provider"] = next_name
            self._reload_providers_combo(next_name)

    def _on_save_all(self):
        self.cfg = self._collect_current_form_config()
        cfg_mod.save_config(self.cfg)
        self.accept()


class CheckableHeaderView(QtWidgets.QHeaderView):
    check_toggled = QtCore.Signal(bool) if PYSIDE_VER == 6 else QtCore.pyqtSignal(bool)
    toggled = check_toggled

    def __init__(self, orientation, parent=None):
        super().__init__(orientation, parent)
        self._check_visible = False
        self._checked = False
        self.setSectionsClickable(True)

    def set_check_visible(self, visible):
        self._check_visible = bool(visible)
        if not self._check_visible:
            self._checked = False
        self.viewport().update()

    def set_checked(self, checked):
        self._checked = bool(checked)
        self.viewport().update()

    def is_checked(self):
        return self._checked

    def _checkbox_rect(self, section_rect):
        size = 16
        x = section_rect.left() + 8
        y = section_rect.top() + (section_rect.height() - size) // 2
        return QtCore.QRect(x, y, size, size)

    def paintSection(self, painter, rect, logicalIndex):
        painter.save()
        super().paintSection(painter, rect, logicalIndex)
        painter.restore()
        if logicalIndex == 0 and self._check_visible:
            painter.save()
            opt = QtWidgets.QStyleOptionButton()
            opt.rect = self._checkbox_rect(rect)
            opt.state = QtWidgets.QStyle.State_Enabled
            if self._checked:
                opt.state |= QtWidgets.QStyle.State_On
            else:
                opt.state |= QtWidgets.QStyle.State_Off
            self.style().drawControl(QtWidgets.QStyle.CE_CheckBox, opt, painter)
            painter.restore()

    def mousePressEvent(self, event):
        if self._check_visible:
            pos = event.position().toPoint() if PYSIDE_VER == 6 else event.pos()
            idx = self.logicalIndexAt(pos)
            if idx == 0:
                sec_rect = QtCore.QRect(
                    self.sectionViewportPosition(0),
                    0,
                    self.sectionSize(0),
                    self.height(),
                )
                if self._checkbox_rect(sec_rect).adjusted(-4, -4, 4, 4).contains(pos):
                    self._checked = not self._checked
                    self.viewport().update()
                    self.check_toggled.emit(self._checked)
                    event.accept()
                    return
        super().mousePressEvent(event)
class ScriptLibraryWindow(QtWidgets.QDialog):
    cloud_source_ready = QtCore.Signal(str, str, str) if PYSIDE_VER == 6 else QtCore.pyqtSignal(str, str, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.cfg = cfg_mod.load_config()
        self.lang = "en"
        self.all_items = []
        self.filtered_items = []
        self.source_checks = {}
        self._transfer_mode = False
        self._transfer_checked_uids = set()
        self._populating_table = False
        self._active_workers = 0
        self._refresh_generation = 0
        self._pending_sources = set()

        self.setWindowTitle(tr(self.lang, "title", "Nuke Script & Node Graph Library"))
        self.resize(1240, 760)
        self.setMinimumSize(960, 600)

        self.cloud_source_ready.connect(self._on_cloud_source_ready)
        self._build_ui()
        self._retranslate_ui()
        self.refresh_all_sources(force_refresh=False)

    def _build_ui(self):
        main_layout = QtWidgets.QVBoxLayout(self)
        main_layout.setContentsMargins(10, 10, 10, 10)
        main_layout.setSpacing(8)

        # Top toolbar
        top_bar = QtWidgets.QHBoxLayout()
        top_bar.setSpacing(6)

        self.btn_add_nodes = QtWidgets.QPushButton()
        self.btn_add_nodes.setStyleSheet(
            "QPushButton { background-color: #d97706; color: #fff; font-weight: bold; padding: 6px 12px; border-radius: 4px; }"
            "QPushButton:hover { background-color: #f59e0b; }"
        )
        self.btn_add_nodes.clicked.connect(lambda: self.on_add_item("nodes"))

        self.btn_add_py = QtWidgets.QPushButton()
        self.btn_add_py.setStyleSheet(
            "QPushButton { background-color: #2563eb; color: #fff; font-weight: bold; padding: 6px 12px; border-radius: 4px; }"
            "QPushButton:hover { background-color: #3b82f6; }"
        )
        self.btn_add_py.clicked.connect(lambda: self.on_add_item("python"))

        self.btn_transfer_mode = QtWidgets.QPushButton()
        self.btn_transfer_mode.setStyleSheet(
            "QPushButton { background-color: #0d9488; color: #fff; font-weight: bold; padding: 6px 12px; border-radius: 4px; }"
            "QPushButton:hover { background-color: #14b8a6; }"
        )
        self.btn_transfer_mode.clicked.connect(lambda: self.on_toggle_transfer_mode(True))

        self.btn_refresh = QtWidgets.QPushButton("🔄")
        self.btn_refresh.setFixedSize(34, 30)
        self.btn_refresh.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_refresh.setStyleSheet(
            "QPushButton { background-color: #2a2a2a; color: #eee; border: 1px solid #444; border-radius: 4px; font-size: 14px; }"
            "QPushButton:hover { background-color: #1e3a5f; border: 1px solid #38bdf8; }"
            "QPushButton:pressed { background-color: #0284c7; }"
        )
        self.btn_refresh.clicked.connect(lambda: self.refresh_all_sources(force_refresh=True))

        top_bar.addWidget(self.btn_add_nodes)
        top_bar.addWidget(self.btn_add_py)
        top_bar.addWidget(self.btn_transfer_mode)
        top_bar.addWidget(self.btn_refresh)
        top_bar.addStretch()

        self.btn_settings = QtWidgets.QPushButton()
        self.btn_settings.clicked.connect(self.on_open_settings)

        self.btn_about = QtWidgets.QPushButton()
        self.btn_about.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_about.setStyleSheet(
            "QPushButton { background-color: #d97706; color: #ffffff; font-weight: bold; "
            "border: 1px solid #f59e0b; border-radius: 4px; padding: 5px 12px; }"
            "QPushButton:hover { background-color: #f59e0b; border-color: #fbbf24; }"
            "QPushButton:pressed { background-color: #b45309; }"
        )
        self.btn_about.clicked.connect(self.on_open_about)

        top_bar.addWidget(self.btn_settings)
        top_bar.addWidget(self.btn_about)
        main_layout.addLayout(top_bar)

        # Sources bar
        src_frame = QtWidgets.QFrame()
        src_frame.setStyleSheet("QFrame { background-color: #222; border: 1px solid #333; border-radius: 4px; }")
        src_layout = QtWidgets.QHBoxLayout(src_frame)
        src_layout.setContentsMargins(8, 5, 8, 5)
        src_layout.setSpacing(12)

        self.lbl_sources = QtWidgets.QLabel()
        self.lbl_sources.setStyleSheet("border: none; font-weight: bold; color: #bbb;")
        src_layout.addWidget(self.lbl_sources)

        saved_enabled = self.cfg.get("enabled_sources", None)
        for sk in SOURCE_ORDER:
            cb = QtWidgets.QCheckBox(get_source_badge_text(self.cfg, sk))
            cb.setStyleSheet("border: none; color: #eee;")
            if isinstance(saved_enabled, list):
                cb.setChecked(sk in saved_enabled)
            else:
                cb.setChecked(sk == "local")
            cb.toggled.connect(lambda checked, key=sk: self.on_source_toggled(key, checked))
            self.source_checks[sk] = cb
            src_layout.addWidget(cb)

        src_layout.addStretch()
        self.lbl_status = QtWidgets.QLabel("")
        self.lbl_status.setStyleSheet("border: none; color: #38bdf8; font-size: 11px;")
        src_layout.addWidget(self.lbl_status)
        main_layout.addWidget(src_frame)

        # Transfer bar (hidden by default)
        self.transfer_bar = QtWidgets.QFrame()
        self.transfer_bar.setVisible(False)
        self.transfer_bar.setStyleSheet(
            "QFrame { background-color: #133b37; border: 1px solid #14b8a6; border-radius: 4px; }"
        )
        tb_layout = QtWidgets.QHBoxLayout(self.transfer_bar)
        tb_layout.setContentsMargins(8, 5, 8, 5)

        self.lbl_transfer_info = QtWidgets.QLabel()
        self.lbl_transfer_info.setStyleSheet("border: none; color: #ccfbf1; font-weight: bold;")
        tb_layout.addWidget(self.lbl_transfer_info)

        self.cmb_transfer_target = QtWidgets.QComboBox()
        tb_layout.addWidget(self.cmb_transfer_target)
        tb_layout.addStretch()

        self.btn_transfer_exec = QtWidgets.QPushButton()
        self.btn_transfer_exec.setStyleSheet(
            "QPushButton { background-color: #16a34a; color: #fff; font-weight: bold; padding: 5px 14px; border-radius: 4px; }"
            "QPushButton:hover { background-color: #22c55e; }"
        )
        self.btn_transfer_exec.clicked.connect(self.on_execute_transfer)

        self.btn_transfer_cancel = QtWidgets.QPushButton()
        self.btn_transfer_cancel.clicked.connect(self.on_cancel_transfer_mode)

        tb_layout.addWidget(self.btn_transfer_exec)
        tb_layout.addWidget(self.btn_transfer_cancel)
        main_layout.addWidget(self.transfer_bar)

        # Filter & View mode bar
        flt_bar = QtWidgets.QHBoxLayout()
        flt_bar.setSpacing(8)

        self.ed_search = QtWidgets.QLineEdit()
        self.ed_search.setClearButtonEnabled(True)
        self.ed_search.textChanged.connect(self.apply_filters)

        self.cmb_tag_filter = QtWidgets.QComboBox()
        self.cmb_tag_filter.setMinimumWidth(150)
        self.cmb_tag_filter.currentIndexChanged.connect(self.apply_filters)

        self.chk_only_fav = QtWidgets.QCheckBox()
        self.chk_only_fav.toggled.connect(self.apply_filters)

        self.cmb_view_mode = QtWidgets.QComboBox()
        self.cmb_view_mode.setFixedWidth(165)
        self.cmb_view_mode.currentIndexChanged.connect(self.on_view_mode_changed)

        flt_bar.addWidget(self.ed_search, 1)
        flt_bar.addWidget(self.cmb_tag_filter)
        flt_bar.addWidget(self.chk_only_fav)
        flt_bar.addWidget(self.cmb_view_mode)
        main_layout.addLayout(flt_bar)

        # Main splitter: left list/icons, right preview & actions
        splitter = QtWidgets.QSplitter(QtCore.Qt.Horizontal)

        left_widget = QtWidgets.QWidget()
        left_v = QtWidgets.QVBoxLayout(left_widget)
        left_v.setContentsMargins(0, 0, 0, 0)

        self.view_stack = QtWidgets.QStackedWidget()

        # Page 0: Table
        self.table = QtWidgets.QTableWidget(0, 4)
        self.table_header = CheckableHeaderView(QtCore.Qt.Horizontal, self.table)
        self.table.setHorizontalHeader(self.table_header)
        self.table_header.check_toggled.connect(self._on_header_check_toggled)

        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)

        hdr = self.table.horizontalHeader()
        if PYSIDE_VER == 6:
            hdr.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeToContents)
            hdr.setSectionResizeMode(1, QtWidgets.QHeaderView.Stretch)
            hdr.setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeToContents)
            hdr.setSectionResizeMode(3, QtWidgets.QHeaderView.ResizeToContents)
        else:
            hdr.setResizeMode(0, QtWidgets.QHeaderView.ResizeToContents)
            hdr.setResizeMode(1, QtWidgets.QHeaderView.Stretch)
            hdr.setResizeMode(2, QtWidgets.QHeaderView.ResizeToContents)
            hdr.setResizeMode(3, QtWidgets.QHeaderView.ResizeToContents)

        self.table.itemSelectionChanged.connect(self.on_table_selection_changed)
        self.table.cellDoubleClicked.connect(lambda _r, _c: self.on_insert_clicked())
        self.table.itemChanged.connect(self.on_table_item_changed)
        self.view_stack.addWidget(self.table)

        # Page 1: Icon grid
        self.icon_list = QtWidgets.QListWidget()
        self.icon_list.setViewMode(QtWidgets.QListView.IconMode)
        self.icon_list.setResizeMode(QtWidgets.QListView.Adjust)
        self.icon_list.setMovement(QtWidgets.QListView.Static)
        self.icon_list.setSpacing(10)
        self.icon_list.setWordWrap(True)
        self.icon_list.itemSelectionChanged.connect(self.on_icon_selection_changed)
        self.icon_list.itemDoubleClicked.connect(lambda _it: self.on_insert_clicked())
        self.icon_list.itemChanged.connect(self.on_icon_item_changed)
        self.view_stack.addWidget(self.icon_list)

        left_v.addWidget(self.view_stack)
        splitter.addWidget(left_widget)

        # Right preview panel
        right_widget = QtWidgets.QWidget()
        right_v = QtWidgets.QVBoxLayout(right_widget)
        right_v.setContentsMargins(6, 0, 0, 0)
        right_v.setSpacing(8)

        prev_hdr = QtWidgets.QHBoxLayout()
        self.lbl_prev_title = QtWidgets.QLabel("<b>Graph Preview</b>")
        prev_hdr.addWidget(self.lbl_prev_title)
        prev_hdr.addStretch()

        self.btn_zoom_out = QtWidgets.QPushButton("-")
        self.btn_zoom_out.setFixedWidth(30)
        self.btn_zoom_in = QtWidgets.QPushButton("+")
        self.btn_zoom_in.setFixedWidth(30)
        self.btn_zoom_fit = QtWidgets.QPushButton("Fit")
        self.btn_zoom_fit.setFixedWidth(44)
        self.btn_fullscreen = QtWidgets.QPushButton()

        prev_hdr.addWidget(self.btn_zoom_out)
        prev_hdr.addWidget(self.btn_zoom_in)
        prev_hdr.addWidget(self.btn_zoom_fit)
        prev_hdr.addWidget(self.btn_fullscreen)
        right_v.addLayout(prev_hdr)

        self.preview_view = GraphGraphicsView(self)
        self.preview_view.setMinimumHeight(250)
        right_v.addWidget(self.preview_view, 2)

        self.btn_zoom_out.clicked.connect(self.preview_view.zoom_out)
        self.btn_zoom_in.clicked.connect(self.preview_view.zoom_in)
        self.btn_zoom_fit.clicked.connect(self.preview_view.fit_view)
        self.btn_fullscreen.clicked.connect(self.on_open_fullscreen_preview)

        self.lbl_item_meta = QtWidgets.QLabel("")
        self.lbl_item_meta.setWordWrap(True)
        self.lbl_item_meta.setStyleSheet("color: #aaa; font-size: 11px;")
        right_v.addWidget(self.lbl_item_meta)

        self.txt_preview_desc = QtWidgets.QPlainTextEdit()
        self.txt_preview_desc.setReadOnly(True)
        self.txt_preview_desc.setMaximumHeight(115)
        right_v.addWidget(self.txt_preview_desc, 1)

        # Action buttons
        act_row1 = QtWidgets.QHBoxLayout()
        self.btn_insert = QtWidgets.QPushButton()
        self.btn_insert.setStyleSheet(
            "QPushButton { background-color: #16a34a; color: #fff; font-weight: bold; padding: 8px 14px; border-radius: 4px; }"
            "QPushButton:hover { background-color: #22c55e; }"
        )
        self.btn_insert.clicked.connect(self.on_insert_clicked)

        self.btn_favorite = QtWidgets.QPushButton()
        self.btn_favorite.clicked.connect(self.on_toggle_favorite_clicked)

        act_row1.addWidget(self.btn_insert, 2)
        act_row1.addWidget(self.btn_favorite, 1)
        right_v.addLayout(act_row1)

        act_row2 = QtWidgets.QHBoxLayout()
        self.btn_edit = QtWidgets.QPushButton()
        self.btn_edit.clicked.connect(self.on_edit_item)

        self.btn_delete = QtWidgets.QPushButton()
        self.btn_delete.setStyleSheet(
            "QPushButton { background-color: #7f1d1d; color: #fff; padding: 6px 12px; border-radius: 4px; }"
            "QPushButton:hover { background-color: #991b1b; }"
        )
        self.btn_delete.clicked.connect(self.on_delete_item)

        act_row2.addWidget(self.btn_edit)
        act_row2.addWidget(self.btn_delete)
        right_v.addLayout(act_row2)

        splitter.addWidget(right_widget)
        splitter.setSizes([720, 500])
        main_layout.addWidget(splitter, 1)

    def _tr(self, key, fallback):
        return tr("en", key, fallback)

    def _normalize_view_mode(self, raw_mode):
        m = str(raw_mode or "").strip().lower()
        if m in ("large", "large_icons"):
            return "large_icons"
        if m in ("medium", "normal", "medium_icons"):
            return "medium_icons"
        return "table"

    def _retranslate_ui(self):
        self.lang = "en"
        self.setWindowTitle(self._tr("title", "Nuke Script & Node Graph Library"))
        if hasattr(self, "btn_add_nodes"):
            self.btn_add_nodes.setText(self._tr("btn_add_nodes", "+ Add Selected Nodes"))
        if hasattr(self, "btn_add_py"):
            self.btn_add_py.setText(self._tr("btn_add_py", "+ Add Python Script"))
        if hasattr(self, "btn_transfer_mode"):
            self.btn_transfer_mode.setText(self._tr("btn_import_cloud", "Copy to PC"))
        if hasattr(self, "btn_refresh"):
            self.btn_refresh.setToolTip("Refresh list and reload scripts from local folders & cloud")
        if hasattr(self, "btn_settings"):
            self.btn_settings.setText(self._tr("btn_settings", "Settings & Cloud"))
        if hasattr(self, "btn_about"):
            self.btn_about.setText(self._tr("btn_about", "About"))
        if hasattr(self, "lbl_sources"):
            self.lbl_sources.setText("Sources:")
        if hasattr(self, "source_checks"):
            for sk, cb in self.source_checks.items():
                cb.setText(get_source_badge_text(self.cfg, sk))
        if hasattr(self, "lbl_transfer_info"):
            self.lbl_transfer_info.setText(
                self._tr("lbl_import_hint", "Check external items to copy into your local library:")
            )
        if hasattr(self, "cmb_transfer_target"):
            cur_t = self.cmb_transfer_target.currentData() or "local"
            self.cmb_transfer_target.blockSignals(True)
            self.cmb_transfer_target.clear()
            self.cmb_transfer_target.addItem(get_source_badge_text(self.cfg, "local"), "local")
            if _normalize_dir_path(self.cfg.get("library_dir_2") or ""):
                self.cmb_transfer_target.addItem(get_source_badge_text(self.cfg, "local_2"), "local_2")
            idx_t = self.cmb_transfer_target.findData(cur_t)
            if idx_t >= 0:
                self.cmb_transfer_target.setCurrentIndex(idx_t)
            self.cmb_transfer_target.blockSignals(False)
        if hasattr(self, "btn_transfer_exec"):
            self.btn_transfer_exec.setText(self._tr("btn_import_confirm", "Copy Selected"))
        if hasattr(self, "btn_transfer_cancel"):
            self.btn_transfer_cancel.setText(self._tr("btn_import_cancel", "Cancel"))
        if hasattr(self, "ed_search"):
            self.ed_search.setPlaceholderText(
                self._tr("ph_search", "Search by name, tags, or description...")
            )
        if hasattr(self, "chk_only_fav"):
            self.chk_only_fav.setText("★ Favorites Only")
        if hasattr(self, "cmb_view_mode"):
            raw_v = self.cmb_view_mode.currentData() or self.cfg.get("view_mode") or "large_icons"
            cur_v = self._normalize_view_mode(raw_v)
            self.cmb_view_mode.blockSignals(True)
            self.cmb_view_mode.clear()
            self.cmb_view_mode.addItem(self._tr("view_table", "Table"), "table")
            self.cmb_view_mode.addItem(self._tr("view_large", "Large Icons"), "large_icons")
            self.cmb_view_mode.addItem(self._tr("view_normal", "Normal Icons"), "medium_icons")
            idx_v = self.cmb_view_mode.findData(cur_v)
            self.cmb_view_mode.setCurrentIndex(idx_v if idx_v >= 0 else 1)
            self.cmb_view_mode.blockSignals(False)
        if hasattr(self, "table"):
            self.table.setHorizontalHeaderLabels([
                "Source",
                self._tr("col_name", "Name"),
                self._tr("col_type", "Type"),
                self._tr("col_tags", "Tags"),
            ])
        if hasattr(self, "lbl_prev_title"):
            self.lbl_prev_title.setText("<b>Graph Preview</b>")
        if hasattr(self, "btn_fullscreen"):
            self.btn_fullscreen.setText(self._tr("btn_fullscreen", "Full Screen"))
        if hasattr(self, "btn_insert"):
            self.btn_insert.setText(self._tr("btn_insert", "Insert into Nuke Graph"))
        if hasattr(self, "btn_edit"):
            self.btn_edit.setText(self._tr("btn_edit", "Edit"))
        if hasattr(self, "btn_delete"):
            self.btn_delete.setText(self._tr("btn_delete", "Delete"))
        self._rebuild_tag_filter_combo()
        self._update_favorite_button_text(self._get_selected_item())

    def on_source_toggled(self, source_key, checked):
        active_keys = [k for k, chk in self.source_checks.items() if chk.isChecked()]
        self.cfg["enabled_sources"] = active_keys
        cfg_mod.save_config(self.cfg)
        if not active_keys:
            self.all_items = []
            self.filtered_items = []
            self._rebuild_tag_filter_combo()
            self._render_items()
            self.lbl_status.setText("Select at least one source.")
            return
        self.refresh_all_sources(force_refresh=False)

    def _get_local_dir_for_source(self, source_key):
        if source_key == "local_2":
            return _normalize_dir_path(self.cfg.get("library_dir_2") or "")
        raw = _normalize_dir_path(self.cfg.get("library_dir") or "")
        if not raw and hasattr(cfg_mod, "get_default_library_dir"):
            raw = _normalize_dir_path(cfg_mod.get_default_library_dir())
        if not raw:
            raw = os.path.join(os.path.expanduser("~"), ".nuke", "nuke_script_library", "library_data")
        return raw

    def _ensure_local_dirs(self, base_dir):
        base_dir = _normalize_dir_path(base_dir)
        if not base_dir:
            return
        os.makedirs(base_dir, exist_ok=True)
        os.makedirs(os.path.join(base_dir, "scripts"), exist_ok=True)
        os.makedirs(os.path.join(base_dir, "thumbs"), exist_ok=True)

    def _get_cloud_url_for_source(self, source_key):
        mapping = {
            "yandex_link_1": self.cfg.get("yandex_public_url") or self.cfg.get("yandex_link_1") or "",
            "yandex_link_2": self.cfg.get("yandex_public_url_2") or self.cfg.get("yandex_link_2") or "",
            "google_link_1": self.cfg.get("google_public_url") or self.cfg.get("google_link_1") or "",
            "google_link_2": self.cfg.get("google_public_url_2") or self.cfg.get("google_link_2") or "",
        }
        return str(mapping.get(source_key, "")).strip()

    def _load_local_valid_items(self, lib_dir, source_key="local"):
        lib_dir = _normalize_dir_path(lib_dir)
        if not lib_dir or not os.path.isdir(lib_dir):
            return []
        manifest_path = os.path.join(lib_dir, "manifest.json")
        if not os.path.isfile(manifest_path):
            return []
        try:
            with open(manifest_path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            return []
        raw_items = data.get("items", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])
        valid = []
        changed = False
        for it in raw_items:
            if not isinstance(it, dict):
                continue
            rec = cfg_mod.sanitize_item_record(it) if hasattr(cfg_mod, "sanitize_item_record") else dict(it)
            if not rec:
                continue
            rec["_source"] = source_key
            rec["_base_dir"] = lib_dir
            rec["favorite"] = _is_item_favorited(rec, self.cfg)
            sf = (rec.get("script_file") or "").strip()
            if sf:
                full_sf = sf if os.path.isabs(sf) else os.path.join(lib_dir, sf)
                if not os.path.isfile(full_sf):
                    alt_sf = os.path.join(lib_dir, "scripts", os.path.basename(sf))
                    if os.path.isfile(alt_sf):
                        rec["script_file"] = os.path.join("scripts", os.path.basename(sf))
                    else:
                        changed = True
                        continue
            tf = (rec.get("thumb_file") or "").strip()
            if tf:
                full_tf = tf if os.path.isabs(tf) else os.path.join(lib_dir, tf)
                if not os.path.isfile(full_tf):
                    alt_tf = os.path.join(lib_dir, "thumbs", os.path.basename(tf))
                    if os.path.isfile(alt_tf):
                        rec["thumb_file"] = os.path.join("thumbs", os.path.basename(tf))
            valid.append(rec)

        if changed and len(valid) > 0:
            try:
                clean_list = [{k: v for k, v in rec.items() if not k.startswith("_")} for rec in valid]
                with open(manifest_path, "w", encoding="utf-8") as f:
                    json.dump({"version": 2, "items": clean_list}, f, ensure_ascii=False, indent=2)
            except Exception:
                pass
        return valid

    def _parse_cloud_fetch_result(self, res, source_key):
        base_dir = ""
        raw_items = []
        if isinstance(res, str):
            base_dir = res
        elif isinstance(res, (tuple, list)):
            for part in res:
                if isinstance(part, str) and not base_dir:
                    base_dir = part
                elif isinstance(part, list):
                    raw_items = part
                elif isinstance(part, dict):
                    raw_items = part.get("items", [])
        elif isinstance(res, dict):
            base_dir = res.get("base_dir") or res.get("dir") or res.get("temp_dir") or ""
            raw_items = res.get("items", [])

        if not raw_items and base_dir and os.path.isdir(base_dir):
            mpath = os.path.join(base_dir, "manifest.json")
            if os.path.isfile(mpath):
                try:
                    with open(mpath, "r", encoding="utf-8") as f:
                        mdata = json.load(f)
                    raw_items = mdata.get("items", []) if isinstance(mdata, dict) else (mdata if isinstance(mdata, list) else [])
                except Exception:
                    raw_items = []

        out = []
        for it in raw_items:
            if not isinstance(it, dict):
                continue
            rec = cfg_mod.sanitize_item_record(it) if hasattr(cfg_mod, "sanitize_item_record") else dict(it)
            if not rec:
                continue
            rec["_source"] = source_key
            if base_dir:
                rec["_base_dir"] = base_dir
            rec["favorite"] = _is_item_favorited(rec, self.cfg)
            out.append(rec)
        return out

    def _fetch_single_source_worker(self, source_key, force_refresh=False):
        try:
            pub_url = self._get_cloud_url_for_source(source_key)
            if not pub_url:
                self.cloud_source_ready.emit(source_key, "[]", "")
                return

            fn = None
            if source_key.startswith("yandex"):
                fn = getattr(cloud_sync, "yandex_public_fetch_to_temp", None)
            elif source_key.startswith("google"):
                fn = getattr(cloud_sync, "google_public_fetch_to_temp", None)

            if fn is None:
                self.cloud_source_ready.emit(source_key, "[]", f"Fetch function missing for {source_key}")
                return

            import inspect, tempfile
            cache_dir = os.path.join(tempfile.gettempdir(), f"nuke_lib_cache_{source_key}")
            os.makedirs(cache_dir, exist_ok=True)
            sig = inspect.signature(fn)
            params = list(sig.parameters.keys())
            kwargs = {}
            if "use_cache" in params:
                kwargs["use_cache"] = not force_refresh
            px = (self.cfg.get("proxy") or self.cfg.get("proxy_url") or "").strip()
            if "proxy_url" in params:
                kwargs["proxy_url"] = px
            elif "proxy" in params:
                kwargs["proxy"] = px

            if len(params) >= 2 and params[1] in ("cache_dir", "temp_dir", "dest_dir"):
                res = fn(pub_url, cache_dir, **kwargs)
            else:
                res = fn(pub_url, **kwargs)

            items = self._parse_cloud_fetch_result(res, source_key)
            self.cloud_source_ready.emit(source_key, json.dumps(items, ensure_ascii=False), "")
        except Exception as e:
            self.cloud_source_ready.emit(source_key, "[]", f"{source_key}: {e}")

    def refresh_all_sources(self, force_refresh=False):
        self.cfg = cfg_mod.load_config()
        active_keys = [k for k, chk in self.source_checks.items() if chk.isChecked()]
        if not active_keys:
            self.all_items = []
            self.filtered_items = []
            self._rebuild_tag_filter_combo()
            self._render_items()
            self.lbl_status.setText("Select at least one source.")
            return

        new_items = []
        cloud_keys = []
        for sk in active_keys:
            if sk in ("local", "local_2"):
                ldir = self._get_local_dir_for_source(sk)
                new_items.extend(self._load_local_valid_items(ldir, sk))
            else:
                if self._get_cloud_url_for_source(sk):
                    cloud_keys.append(sk)

        self.all_items = new_items
        self._pending_sources = set(cloud_keys)
        self._rebuild_tag_filter_combo()
        self.apply_filters()

        if not cloud_keys:
            self.lbl_status.setText(f"Items: {len(self.all_items)}")
            return

        self.lbl_status.setText(f"Local: {len(self.all_items)}, syncing {len(cloud_keys)} cloud...")
        for ck in cloud_keys:
            t = threading.Thread(
                target=self._fetch_single_source_worker,
                args=(ck, force_refresh),
                daemon=True,
            )
            t.start()

    def _on_cloud_source_ready(self, source_key, items_json, err_msg):
        if not hasattr(self, "_pending_sources"):
            self._pending_sources = set()
        self._pending_sources.discard(source_key)
        self.cfg = cfg_mod.load_config()
        chk = self.source_checks.get(source_key)
        if chk and chk.isChecked():
            try:
                loaded = json.loads(items_json) if items_json else []
            except Exception:
                loaded = []
            self.all_items = [it for it in self.all_items if it.get("_source") != source_key]
            for it in loaded:
                if isinstance(it, dict):
                    it["_source"] = source_key
                    it["favorite"] = _is_item_favorited(it, self.cfg)
                    self.all_items.append(it)
            self._rebuild_tag_filter_combo()
            self.apply_filters()

        if self._pending_sources:
            self.lbl_status.setText(f"Items: {len(self.filtered_items)} (syncing {len(self._pending_sources)}...)")
        else:
            if err_msg:
                self.lbl_status.setText(f"Items: {len(self.filtered_items)} | Warning: {err_msg}")
            else:
                self.lbl_status.setText(f"Ready. Total: {len(self.filtered_items)}")

    def _rebuild_tag_filter_combo(self):
        if not hasattr(self, "cmb_tag_filter"):
            return
        prev = self.cmb_tag_filter.currentData() or ""
        all_tags = set()
        for it in self.all_items:
            for t in (it.get("tags") or []):
                ts = str(t).strip()
                if ts:
                    all_tags.add(ts)
        self.cmb_tag_filter.blockSignals(True)
        self.cmb_tag_filter.clear()
        self.cmb_tag_filter.addItem(self._tr("tag_all", "All Tags"), "")
        for tg in sorted(all_tags, key=lambda x: x.lower()):
            self.cmb_tag_filter.addItem(f"#{tg}", tg)
        idx = self.cmb_tag_filter.findData(prev)
        self.cmb_tag_filter.setCurrentIndex(idx if idx >= 0 else 0)
        self.cmb_tag_filter.blockSignals(False)

    def apply_filters(self, *_args):
        q = (self.ed_search.text() if hasattr(self, "ed_search") else "").strip().lower()
        tag_filter = (self.cmb_tag_filter.currentData() if hasattr(self, "cmb_tag_filter") else "").strip().lower()
        only_fav = bool(self.chk_only_fav.isChecked()) if hasattr(self, "chk_only_fav") else False

        res = []
        for it in self.all_items:
            if not isinstance(it, dict):
                continue
            if only_fav and not it.get("favorite"):
                continue
            tags = [str(x).strip() for x in (it.get("tags") or []) if str(x).strip()]
            if tag_filter and tag_filter not in [x.lower() for x in tags]:
                continue
            if q:
                hay = " ".join([
                    str(it.get("title") or ""),
                    str(it.get("description") or ""),
                    " ".join(tags),
                ]).lower()
                if q not in hay:
                    continue
            res.append(it)

        self.filtered_items = res
        self._render_items()
        if not getattr(self, "_pending_sources", set()):
            self.lbl_status.setText(f"Showing {len(self.filtered_items)} of {len(self.all_items)}")

    def on_view_mode_changed(self, _index=0):
        mode = self._normalize_view_mode(self.cmb_view_mode.currentData() or "table")
        self.cfg["view_mode"] = mode
        cfg_mod.save_config(self.cfg)
        self._render_items()
    def _resolve_item_thumb_path(self, item):
        if not isinstance(item, dict):
            return ""
        tf = (item.get("thumb_file") or "").strip()
        base_dir = (item.get("_base_dir") or "").strip()
        if not base_dir:
            sk = item.get("_source") or "local"
            if sk in ("local", "local_2"):
                base_dir = self._get_local_dir_for_source(sk)
        if tf:
            if os.path.isabs(tf) and os.path.isfile(tf):
                return tf
            if base_dir:
                cand1 = os.path.join(base_dir, tf)
                if os.path.isfile(cand1):
                    return cand1
                cand2 = os.path.join(base_dir, "thumbs", os.path.basename(tf))
                if os.path.isfile(cand2):
                    return cand2
        item_id = (item.get("id") or "").strip()
        if item_id and base_dir:
            cand3 = os.path.join(base_dir, "thumbs", f"{item_id}.png")
            if os.path.isfile(cand3):
                return cand3
        return ""

    def _resolve_item_file_path(self, item):
        if not isinstance(item, dict):
            return ""
        sf = (item.get("script_file") or "").strip()
        base_dir = (item.get("_base_dir") or "").strip()
        if not base_dir:
            sk = item.get("_source") or "local"
            if sk in ("local", "local_2"):
                base_dir = self._get_local_dir_for_source(sk)
        if sf:
            if os.path.isabs(sf) and os.path.isfile(sf):
                return sf
            if base_dir:
                cand1 = os.path.join(base_dir, sf)
                if os.path.isfile(cand1):
                    return cand1
                cand2 = os.path.join(base_dir, "scripts", os.path.basename(sf))
                if os.path.isfile(cand2):
                    return cand2
        item_id = (item.get("id") or "").strip()
        ext = ".py" if (item.get("type") == "python") else ".nk"
        if item_id and base_dir:
            cand3 = os.path.join(base_dir, "scripts", f"{item_id}{ext}")
            if os.path.isfile(cand3):
                return cand3
        return ""

    def _resolve_item_script_path(self, item):
        return self._resolve_item_file_path(item)

    def _make_python_badge_icon(self, size=48):
        pix = QtGui.QPixmap(size, size)
        pix.fill(QtCore.Qt.transparent)
        p = QtGui.QPainter(pix)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        rect = QtCore.QRectF(1, 1, size - 2, size - 2)
        grad = QtGui.QLinearGradient(0, 0, size, size)
        grad.setColorAt(0.0, QtGui.QColor("#2563eb"))
        grad.setColorAt(1.0, QtGui.QColor("#1d4ed8"))
        p.setBrush(grad)
        p.setPen(QtGui.QPen(QtGui.QColor("#facc15"), max(1.2, size * 0.04)))
        p.drawRoundedRect(rect, size * 0.22, size * 0.22)
        p.setPen(QtGui.QColor("#fef08a"))
        f = QtGui.QFont("Consolas", max(7, int(size * 0.36)))
        f.setBold(True)
        p.setFont(f)
        p.drawText(rect, QtCore.Qt.AlignCenter, "PY")
        p.end()
        return QtGui.QIcon(pix)

    def _get_active_view_mode(self):
        raw = ""
        if hasattr(self, "cmb_view_mode"):
            raw = self.cmb_view_mode.currentData() or self.cmb_view_mode.currentText() or ""
        if not raw:
            raw = self.cfg.get("view_mode") or "table"
        m = str(raw).strip().lower()
        if "large" in m:
            return "large_icons"
        if "normal" in m or "medium" in m:
            return "medium_icons"
        return "table"

    def _render_items(self):
        mode = self._get_active_view_mode()
        if mode == "table":
            self.view_stack.setCurrentIndex(0)
            self.table.setVisible(True)
            self.icon_list.setVisible(False)
            self.table.blockSignals(True)
            self.table.setRowCount(0)
            for row_idx, it in enumerate(self.filtered_items):
                self.table.insertRow(row_idx)
                sk = it.get("_source") or "local"
                is_external = sk not in ("local", "local_2")
                is_py = (str(it.get("type") or "").lower() == "python")

                meta = SOURCE_META.get(sk, {"color": "#888888"})
                src_label = get_source_display_name(self.cfg, sk)
                c0 = QtWidgets.QTableWidgetItem(src_label)
                c0.setIcon(make_source_icon(meta.get("color", "#888888")))
                c0.setData(QtCore.Qt.UserRole, row_idx)
                if self._transfer_mode and is_external:
                    c0.setFlags(c0.flags() | QtCore.Qt.ItemIsUserCheckable)
                    c0.setCheckState(QtCore.Qt.Unchecked)
                self.table.setItem(row_idx, 0, c0)

                fav_prefix = "★ " if it.get("favorite") else ""
                py_prefix = "🐍 " if is_py else ""
                c1 = QtWidgets.QTableWidgetItem(f"{fav_prefix}{py_prefix}{it.get('title') or 'Untitled'}")
                if is_py:
                    c1.setForeground(QtGui.QColor("#7ec8ff"))
                self.table.setItem(row_idx, 1, c1)

                c2 = QtWidgets.QTableWidgetItem("Python" if is_py else "Nodes")
                if is_py:
                    c2.setIcon(self._make_python_badge_icon(18))
                    c2.setForeground(QtGui.QColor("#facc15"))
                self.table.setItem(row_idx, 2, c2)

                tags_str = ", ".join([str(t) for t in (it.get("tags") or [])])
                self.table.setItem(row_idx, 3, QtWidgets.QTableWidgetItem(tags_str))

            self.table.blockSignals(False)
            if self.filtered_items:
                self.table.selectRow(0)
            else:
                self._update_preview_panel(None)
        else:
            self.view_stack.setCurrentIndex(1)
            self.table.setVisible(False)
            self.icon_list.setVisible(True)
            is_large = (mode == "large_icons")
            sz = QtCore.QSize(210, 155) if is_large else QtCore.QSize(145, 115)
            isz = QtCore.QSize(190, 110) if is_large else QtCore.QSize(125, 72)
            self.icon_list.setGridSize(sz)
            self.icon_list.setIconSize(isz)

            self.icon_list.blockSignals(True)
            self.icon_list.clear()
            for idx, it in enumerate(self.filtered_items):
                sk = it.get("_source") or "local"
                is_external = sk not in ("local", "local_2")
                is_py = (str(it.get("type") or "").lower() == "python")
                fav_prefix = "★ " if it.get("favorite") else ""
                py_prefix = "🐍 " if is_py else ""
                li = QtWidgets.QListWidgetItem(f"{fav_prefix}{py_prefix}{it.get('title') or 'Untitled'}")
                li.setData(QtCore.Qt.UserRole, idx)
                th = self._resolve_item_thumb_path(it)
                if th and os.path.isfile(th):
                    li.setIcon(QtGui.QIcon(th))
                elif is_py:
                    li.setIcon(self._make_python_badge_icon(64))
                else:
                    meta = SOURCE_META.get(sk, {"color": "#888888"})
                    li.setIcon(make_source_icon(meta.get("color", "#888888"), 48))
                if self._transfer_mode and is_external:
                    li.setFlags(li.flags() | QtCore.Qt.ItemIsUserCheckable)
                    li.setCheckState(QtCore.Qt.Unchecked)
                self.icon_list.addItem(li)
            self.icon_list.blockSignals(False)
            self.icon_list.doItemsLayout()
            self.icon_list.repaint()
            if self.filtered_items:
                self.icon_list.setCurrentRow(0)
            else:
                self._update_preview_panel(None)

    def _get_selected_item(self):
        mode = self._get_active_view_mode()
        if mode == "table":
            row = self.table.currentRow()
            if 0 <= row < len(self.filtered_items):
                return self.filtered_items[row]
        else:
            row = self.icon_list.currentRow()
            if 0 <= row < len(self.filtered_items):
                return self.filtered_items[row]
        return None

    def on_table_selection_changed(self):
        self._update_preview_panel(self._get_selected_item())

    def on_icon_selection_changed(self):
        self._update_preview_panel(self._get_selected_item())

    def on_table_item_changed(self, table_item):
        if table_item is None or not self._transfer_mode or table_item.column() != 0:
            return
        total = 0
        checked = 0
        for r in range(self.table.rowCount()):
            c0 = self.table.item(r, 0)
            if c0 and (c0.flags() & QtCore.Qt.ItemIsUserCheckable):
                total += 1
                if c0.checkState() == QtCore.Qt.Checked:
                    checked += 1
        self.table_header.set_checked(total > 0 and checked == total)

    def on_icon_item_changed(self, _list_item):
        pass

    def _update_preview_panel(self, item):
        if not item:
            self.preview_view.clear_image("Select an item to preview")
            self.lbl_item_meta.clear()
            self.txt_preview_desc.clear()
            self.btn_edit.setEnabled(False)
            self.btn_delete.setEnabled(False)
            self.btn_insert.setEnabled(False)
            self._update_favorite_button_text(None)
            return

        th = self._resolve_item_thumb_path(item)
        if th and os.path.isfile(th):
            self.preview_view.load_image(th)
        else:
            self.preview_view.clear_image("No node graph preview")

        sk = item.get("_source") or "local"
        is_py = (str(item.get("type") or "").lower() == "python")
        type_badge = "🐍 Python" if is_py else "Nodes"
        src_label = get_source_badge_text(self.cfg, sk)
        tags_str = ", ".join([str(t) for t in (item.get("tags") or [])]) or "—"
        self.lbl_item_meta.setText(
            f"<b>{item.get('title') or ''}</b> &nbsp;|&nbsp; {type_badge} &nbsp;|&nbsp; {src_label} &nbsp;|&nbsp; Tags: {tags_str}"
        )
        desc = item.get("description") or "No description"
        self.txt_preview_desc.setPlainText(desc)

        is_local = sk in ("local", "local_2")
        self.btn_edit.setEnabled(is_local)
        self.btn_delete.setEnabled(is_local)
        self.btn_insert.setEnabled(True)
        self._update_favorite_button_text(item)

    def _update_favorite_button_text(self, item):
        if not hasattr(self, "btn_favorite"):
            return
        if not item:
            self.btn_favorite.setEnabled(False)
            self.btn_favorite.setText("☆ Favorite")
            return
        self.btn_favorite.setEnabled(True)
        if item.get("favorite"):
            self.btn_favorite.setText("★ Favorited")
        else:
            self.btn_favorite.setText("☆ Favorite")

    def on_toggle_favorite_clicked(self):
        item = self._get_selected_item()
        if not item:
            return
        item_id = str(item.get("id") or "").strip()
        new_state = not bool(item.get("favorite"))

        fresh_cfg = cfg_mod.load_config()
        fav_ids = [str(x).strip() for x in (fresh_cfg.get("favorite_ids") or []) if str(x).strip()]
        unfav_ids = [str(x).strip() for x in (fresh_cfg.get("unfavorited_ids") or []) if str(x).strip()]

        if item_id:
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

        fresh_cfg["favorite_ids"] = fav_ids
        fresh_cfg["unfavorited_ids"] = unfav_ids
        cfg_mod.save_config(fresh_cfg)
        self.cfg = fresh_cfg

        item["favorite"] = new_state
        if item_id:
            for rec in self.all_items:
                if isinstance(rec, dict) and str(rec.get("id") or "").strip() == item_id:
                    rec["favorite"] = new_state
            for rec in self.filtered_items:
                if isinstance(rec, dict) and str(rec.get("id") or "").strip() == item_id:
                    rec["favorite"] = new_state

        sk = item.get("_source") or "local"
        if sk in ("local", "local_2") and item_id:
            ldir = self._get_local_dir_for_source(sk)
            mpath = os.path.join(ldir, "manifest.json")
            if os.path.isfile(mpath):
                try:
                    manifest = cfg_mod.load_manifest(ldir)
                    for rec in manifest.get("items", []):
                        if isinstance(rec, dict) and str(rec.get("id") or "").strip() == item_id:
                            rec["favorite"] = new_state
                    cfg_mod.save_manifest(manifest, ldir)
                except Exception:
                    pass

        self.apply_filters()
        if item_id:
            mode = self._get_active_view_mode()
            for idx, it in enumerate(self.filtered_items):
                if str(it.get("id") or "").strip() == item_id:
                    if mode == "table":
                        self.table.selectRow(idx)
                    else:
                        self.icon_list.setCurrentRow(idx)
                    break
        self._update_favorite_button_text(self._get_selected_item())

    def on_open_fullscreen_preview(self):
        item = self._get_selected_item()
        if not item:
            return
        th = self._resolve_item_thumb_path(item)
        if not th or not os.path.isfile(th):
            QtWidgets.QMessageBox.information(
                self,
                "Preview",
                "No image available for fullscreen preview.",
            )
            return
        dlg = GraphPreviewDialog(item.get("title", ""), th, lang="en", parent=self)
        dlg.exec_()

    def on_toggle_transfer_mode(self, checked=None):
        if checked is None:
            checked = not self._transfer_mode
        self._transfer_mode = bool(checked)
        self.transfer_bar.setVisible(self._transfer_mode)
        self.table_header.set_check_visible(self._transfer_mode)
        self.table_header.set_checked(False)
        self._render_items()

    def on_cancel_transfer_mode(self):
        self.on_toggle_transfer_mode(False)

    def _on_header_check_toggled(self, state):
        target_state = QtCore.Qt.Checked if state else QtCore.Qt.Unchecked
        mode = self._get_active_view_mode()
        if mode == "table":
            self.table.blockSignals(True)
            for r in range(self.table.rowCount()):
                c0 = self.table.item(r, 0)
                if c0 and (c0.flags() & QtCore.Qt.ItemIsUserCheckable):
                    c0.setCheckState(target_state)
            self.table.blockSignals(False)
        else:
            self.icon_list.blockSignals(True)
            for i in range(self.icon_list.count()):
                li = self.icon_list.item(i)
                if li and (li.flags() & QtCore.Qt.ItemIsUserCheckable):
                    li.setCheckState(target_state)
            self.icon_list.blockSignals(False)

    def on_execute_transfer(self):
        selected_items = []
        mode = self._get_active_view_mode()
        if mode == "table":
            for r in range(self.table.rowCount()):
                c0 = self.table.item(r, 0)
                if c0 and c0.checkState() == QtCore.Qt.Checked and 0 <= r < len(self.filtered_items):
                    selected_items.append(self.filtered_items[r])
        else:
            for i in range(self.icon_list.count()):
                li = self.icon_list.item(i)
                if li and li.checkState() == QtCore.Qt.Checked and 0 <= i < len(self.filtered_items):
                    selected_items.append(self.filtered_items[i])

        if not selected_items:
            QtWidgets.QMessageBox.information(
                self,
                "Transfer",
                "No external items checked.",
            )
            return

        target_sk = self.cmb_transfer_target.currentData() or "local"
        dest_dir = self._get_local_dir_for_source(target_sk)
        self._ensure_local_dirs(dest_dir)
        manifest_obj = cfg_mod.load_manifest(dest_dir)
        existing = manifest_obj.get("items", [])

        existing_titles = {
            (x.get("title") or "").strip().lower(): idx
            for idx, x in enumerate(existing)
            if isinstance(x, dict)
        }
        transferred_count = 0

        for it in selected_items:
            title = (it.get("title") or "Untitled").strip()
            t_low = title.lower()
            action = "copy"
            if t_low in existing_titles:
                dlg = DuplicateConflictDialog(title, lang="en", parent=self)
                if dlg.exec_() != QtWidgets.QDialog.Accepted:
                    continue
                action = dlg.choice
                if action == "skip":
                    continue
                elif action == "copy":
                    n = 2
                    new_title = f"{title} ({n})"
                    while new_title.lower() in existing_titles:
                        n += 1
                        new_title = f"{title} ({n})"
                    title = new_title

            new_id = f"item_{int(time.time() * 1000)}_{transferred_count}"
            src_script = self._resolve_item_file_path(it)
            src_thumb = self._resolve_item_thumb_path(it)

            rel_script = ""
            if src_script and os.path.isfile(src_script):
                ext = os.path.splitext(src_script)[1] or (".py" if it.get("type") == "python" else ".nk")
                dst_script = os.path.join(dest_dir, "scripts", f"{new_id}{ext}")
                shutil.copy2(src_script, dst_script)
                rel_script = f"{new_id}{ext}"

            rel_thumb = ""
            if src_thumb and os.path.isfile(src_thumb):
                dst_thumb = os.path.join(dest_dir, "thumbs", f"{new_id}.png")
                shutil.copy2(src_thumb, dst_thumb)
                rel_thumb = f"{new_id}.png"

            new_rec = {
                "id": new_id,
                "title": title,
                "type": it.get("type") or "nodes",
                "tags": list(it.get("tags") or []),
                "description": it.get("description") or "",
                "script_file": rel_script,
                "thumb_file": rel_thumb,
                "favorite": False,
            }

            if action == "replace" and t_low in existing_titles:
                existing[existing_titles[t_low]] = new_rec
            else:
                existing.append(new_rec)
                existing_titles[title.lower()] = len(existing) - 1
            transferred_count += 1

        cfg_mod.save_manifest({"version": 2, "items": existing}, dest_dir)

        self.on_toggle_transfer_mode(False)
        self.refresh_all_sources(force_refresh=False)
        QtWidgets.QMessageBox.information(
            self,
            "Transfer Complete",
            f"Transferred {transferred_count} item(s) to PC.",
        )

    def on_add_item(self, mode="nodes"):
        if mode == "nodes" and nuke is not None:
            try:
                if not nuke.selectedNodes():
                    QtWidgets.QMessageBox.warning(
                        self,
                        "Nuke Script Library",
                        "Select at least one node in Nuke first.",
                    )
                    return
            except Exception:
                pass

        existing_tags = set()
        for it in self.all_items:
            for t in (it.get("tags") or []):
                existing_tags.add(str(t).strip())

        dlg = AddItemDialog(
            mode=mode,
            cfg=self.cfg,
            lang="en",
            existing_tags=sorted(existing_tags),
            parent=self,
        )
        if dlg.exec_() != QtWidgets.QDialog.Accepted or not dlg.result_data:
            return

        res = dlg.result_data
        dest_dir = self._get_local_dir_for_source("local")
        self._ensure_local_dirs(dest_dir)

        item_id = f"item_{int(time.time() * 1000)}"
        rel_script = ""
        rel_thumb = ""

        if mode == "nodes":
            nk_path = os.path.join(dest_dir, "scripts", f"{item_id}.nk")
            if nuke_ops and hasattr(nuke_ops, "export_selected_nodes_nk"):
                nk_txt = nuke_ops.export_selected_nodes_nk()
                with open(nk_path, "w", encoding="utf-8") as f:
                    f.write(nk_txt)
            elif nuke is not None:
                nuke.nodeCopy(nk_path)
            rel_script = f"{item_id}.nk"

            th_path = os.path.join(dest_dir, "thumbs", f"{item_id}.png")
            if nuke_ops and hasattr(nuke_ops, "render_selected_nodes_thumbnail"):
                try:
                    if nuke_ops.render_selected_nodes_thumbnail(th_path):
                        rel_thumb = f"{item_id}.png"
                except Exception:
                    pass
        else:
            py_path = os.path.join(dest_dir, "scripts", f"{item_id}.py")
            with open(py_path, "w", encoding="utf-8") as f:
                f.write(res.get("code") or "")
            rel_script = f"{item_id}.py"

        new_rec = {
            "id": item_id,
            "title": res.get("title") or "Untitled",
            "type": mode,
            "tags": list(res.get("tags") or []),
            "description": res.get("description") or "",
            "script_file": rel_script,
            "thumb_file": rel_thumb,
            "favorite": False,
        }

        manifest_obj = cfg_mod.load_manifest(dest_dir)
        existing = manifest_obj.get("items", [])
        existing.append(new_rec)
        cfg_mod.save_manifest({"version": 2, "items": existing}, dest_dir)

        self.refresh_all_sources(force_refresh=False)

    def on_edit_item(self):
        item = self._get_selected_item()
        if not item:
            return
        sk = item.get("_source") or "local"
        if sk not in ("local", "local_2"):
            return

        existing_tags = set()
        for it in self.all_items:
            for t in (it.get("tags") or []):
                existing_tags.add(str(t).strip())

        script_path = self._resolve_item_file_path(item)
        dlg = AddItemDialog(
            mode=item.get("type") or "nodes",
            cfg=self.cfg,
            lang="en",
            existing_tags=sorted(existing_tags),
            edit_item=item,
            script_path=script_path,
            parent=self,
        )
        if dlg.exec_() != QtWidgets.QDialog.Accepted or not dlg.result_data:
            return

        res = dlg.result_data
        ldir = self._get_local_dir_for_source(sk)
        manifest_obj = cfg_mod.load_manifest(ldir)
        items_list = manifest_obj.get("items", [])

        for rec in items_list:
            if isinstance(rec, dict) and rec.get("id") == item.get("id"):
                rec["title"] = res.get("title") or rec.get("title")
                rec["tags"] = list(res.get("tags") or [])
                rec["description"] = res.get("description") or ""
                if str(rec.get("type") or "").lower() == "python":
                    target_py = script_path or os.path.join(ldir, "scripts", f"{rec.get('id')}.py")
                    os.makedirs(os.path.dirname(target_py), exist_ok=True)
                    with open(target_py, "w", encoding="utf-8") as f:
                        f.write(res.get("code") or "")
                    if not rec.get("script_file"):
                        rec["script_file"] = os.path.basename(target_py)

        cfg_mod.save_manifest({"version": 2, "items": items_list}, ldir)
        self.refresh_all_sources(force_refresh=False)

    def on_delete_item(self):
        item = self._get_selected_item()
        if not item:
            return
        sk = item.get("_source") or "local"
        if sk not in ("local", "local_2"):
            return

        ans = QtWidgets.QMessageBox.question(
            self,
            "Delete Item",
            f"Delete '{item.get('title')}'?",
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
            QtWidgets.QMessageBox.No,
        )
        if ans != QtWidgets.QMessageBox.Yes:
            return

        ldir = self._get_local_dir_for_source(sk)
        sf = self._resolve_item_file_path(item)
        tf = self._resolve_item_thumb_path(item)
        for fp in (sf, tf):
            if fp and os.path.isfile(fp):
                try:
                    os.remove(fp)
                except Exception:
                    pass

        manifest_obj = cfg_mod.load_manifest(ldir)
        items_list = manifest_obj.get("items", [])
        items_list = [x for x in items_list if not (isinstance(x, dict) and x.get("id") == item.get("id"))]
        cfg_mod.save_manifest({"version": 2, "items": items_list}, ldir)

        self.refresh_all_sources(force_refresh=False)

    def on_insert_clicked(self):
        item = self._get_selected_item()
        if not item:
            return
        try:
            script_path = self._resolve_item_script_path(item)
            if not script_path or not os.path.isfile(script_path):
                QtWidgets.QMessageBox.warning(
                    self,
                    "Insert Error",
                    f"Script file not found: {script_path}",
                )
                return

            itype = str(item.get("type") or "nodes").lower()
            if nuke_ops and hasattr(nuke_ops, "insert_library_item"):
                nuke_ops.insert_library_item(script_path, item_type=itype)
            else:
                if itype == "python" or script_path.lower().endswith(".py"):
                    with open(script_path, "r", encoding="utf-8") as f:
                        code_txt = f.read()
                    exec(compile(code_txt, script_path, "exec"), {"__name__": "__main__", "nuke": nuke})
                elif nuke is not None:
                    nuke.nodePaste(script_path)
                else:
                    raise RuntimeError("Nuke Python module is not available.")

            self.lbl_status.setText(f"Inserted: {item.get('title')}")
        except Exception as e:
            QtWidgets.QMessageBox.critical(self, "Insert Error", str(e))

    def on_open_settings(self):
        dlg = SettingsDialog(self.cfg, lang="en", parent=self)
        if dlg.exec_() == QtWidgets.QDialog.Accepted:
            self.cfg = cfg_mod.load_config()
            self._retranslate_ui()
            self.refresh_all_sources(force_refresh=False)

    def on_open_about(self):
        dlg = AboutDialog(lang="en", parent=self)
        dlg.exec_()
