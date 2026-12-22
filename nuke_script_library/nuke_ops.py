import os
import re
import json
import math
import tempfile
import urllib.request
import urllib.error

try:
    import nuke
except ImportError:
    nuke = None

try:
    from PySide6 import QtCore, QtGui, QtWidgets
    PYSIDE_VER = 6
except ImportError:
    try:
        from PySide2 import QtCore, QtGui, QtWidgets
        PYSIDE_VER = 2
    except ImportError:
        QtCore = None
        QtGui = None
        QtWidgets = None
        PYSIDE_VER = 0


_LAST_DAG_POS = None
_DAG_FILTER_INSTALLED = False

HELPER_NODE_PREFIXES = ("AI_NodeBuilder", "AI_GraphBuilder")
FORBIDDEN_KNOB_NAMES = (
    "ai_tab_keys",
    "ai_tab_main",
    "ai_hdr_manage",
    "edit_name",
    "edit_url",
    "edit_model",
    "edit_key",
    "groq_key",
    "ds_key",
    "mistral_key",
    "custom_key",
    "custom_url",
    "custom_model",
    "proxy_url",
)


def _widget_to_dag_coords(widget, local_pos):
    if nuke is None:
        return None
    try:
        zoom = float(nuke.zoom())
        if zoom <= 0.0001:
            zoom = 1.0
        cx, cy = nuke.center()
        w = max(float(widget.width()), 1.0)
        h = max(float(widget.height()), 1.0)
        dag_x = float(cx) + (float(local_pos.x()) - w * 0.5) / zoom
        dag_y = float(cy) + (float(local_pos.y()) - h * 0.5) / zoom
        return (int(round(dag_x)), int(round(dag_y)))
    except Exception:
        return None


def _is_dag_widget(obj):
    if obj is None or not hasattr(obj, "metaObject"):
        return False
    w = obj
    for _ in range(4):
        if w is None:
            break
        try:
            cls_name = w.metaObject().className() or ""
            obj_name = w.objectName() or ""
            if "DAG" in cls_name or "DAG" in obj_name or "NodeGraph" in cls_name or "NodeGraph" in obj_name:
                return True
            w = w.parent() if hasattr(w, "parent") else None
        except Exception:
            break
    return False


class _DagClickFilter(QtCore.QObject if QtCore else object):
    def eventFilter(self, obj, event):
        global _LAST_DAG_POS
        try:
            if QtCore and event.type() == QtCore.QEvent.MouseButtonPress:
                if event.button() == QtCore.Qt.LeftButton and _is_dag_widget(obj):
                    pos = event.position().toPoint() if PYSIDE_VER == 6 else event.pos()
                    dag_xy = _widget_to_dag_coords(obj, pos)
                    if dag_xy is not None:
                        _LAST_DAG_POS = dag_xy
        except Exception:
            pass
        return False


_DAG_FILTER_INSTANCE = None


def install_dag_tracker():
    global _DAG_FILTER_INSTALLED, _DAG_FILTER_INSTANCE
    if _DAG_FILTER_INSTALLED or QtWidgets is None:
        return
    try:
        app = QtWidgets.QApplication.instance()
        if app is not None:
            _DAG_FILTER_INSTANCE = _DagClickFilter(app)
            app.installEventFilter(_DAG_FILTER_INSTANCE)
            _DAG_FILTER_INSTALLED = True
    except Exception:
        pass


def install_dag_click_tracker():
    install_dag_tracker()


def _is_helper_node(node):
    try:
        name = node.name()
        for pref in HELPER_NODE_PREFIXES:
            if name.startswith(pref):
                return True
        for k in ("ai_tab_keys", "edit_key", "ai_tab_main"):
            if k in node.knobs():
                return True
    except Exception:
        pass
    return False


def _get_clean_selected_nodes():
    if nuke is None:
        return []
    return [n for n in nuke.selectedNodes() if not _is_helper_node(n)]


def sanitize_nk_text(nk_text):
    if not nk_text:
        return ""
    out_lines = []
    for line in nk_text.splitlines():
        stripped = line.strip()
        skip = False
        for kname in FORBIDDEN_KNOB_NAMES:
            if f" {kname} " in f" {stripped} " or stripped.startswith(f"{kname} "):
                skip = True
                break
        if not skip:
            out_lines.append(line)
    return "\n".join(out_lines)


def get_selected_nodes_info():
    sel = _get_clean_selected_nodes()
    if not sel:
        return {"count": 0, "summary": "", "names": []}
    lines = []
    names = []
    for n in sel:
        cls = n.Class()
        name = n.name()
        names.append(name)
        details = []
        if cls == "Shuffle2":
            details.append(f"in1={n['in1'].value() if 'in1' in n.knobs() else ''}")
        elif cls == "Merge2":
            details.append(f"op={n['operation'].value() if 'operation' in n.knobs() else 'over'}")
        elif cls in ("Grade", "ColorCorrect"):
            details.append("color grading")
        elif cls in ("RotoPaint", "Roto"):
            details.append("paint/mask")
        elif cls == "FrameHold":
            details.append(f"frame={n['first_frame'].value() if 'first_frame' in n.knobs() else ''}")
        elif cls == "Cryptomatte":
            details.append("cryptomatte")
        extra = f" ({', '.join(details)})" if details else ""
        lines.append(f"- {name} [{cls}]{extra}")
    return {"count": len(sel), "summary": "\n".join(lines), "names": names}


def export_selected_nodes_nk():
    if nuke is None:
        return ""
    all_sel = list(nuke.selectedNodes())
    clean_sel = _get_clean_selected_nodes()
    if not clean_sel:
        return ""

    excluded = [n for n in all_sel if n not in clean_sel]
    for n in excluded:
        try:
            n.setSelected(False)
        except Exception:
            pass

    fd, tmp_nk = tempfile.mkstemp(prefix="nuke_lib_cap_", suffix=".nk")
    os.close(fd)
    try:
        nuke.nodeCopy(tmp_nk)
        with open(tmp_nk, "r", encoding="utf-8", errors="replace") as f:
            raw = f.read()
        return sanitize_nk_text(raw)
    finally:
        for n in excluded:
            try:
                n.setSelected(True)
            except Exception:
                pass
        if os.path.isfile(tmp_nk):
            try:
                os.remove(tmp_nk)
            except Exception:
                pass


def _nuke_color_to_qcolor(val):
    try:
        v = int(val)
        if v > 0:
            r = (v >> 24) & 0xFF
            g = (v >> 16) & 0xFF
            b = (v >> 8) & 0xFF
            if r or g or b:
                return QtGui.QColor(r, g, b)
    except Exception:
        pass
    return None


def _input_port_label(dst_cls, inp_idx):
    if dst_cls in ("Merge2", "Merge", "ChannelMerge", "Keymix"):
        if inp_idx == 0:
            return "B"
        if inp_idx == 1:
            return "A"
        if inp_idx == 2:
            return "mask"
    if dst_cls in ("Copy", "ShuffleCopy"):
        return "B" if inp_idx == 0 else ("A" if inp_idx == 1 else "mask")
    if dst_cls in ("Grade", "ColorCorrect", "Blur", "Defocus", "Roto", "RotoPaint", "Keylight"):
        if inp_idx == 1:
            return "mask"
    if inp_idx > 0:
        return f"in{inp_idx}"
    return ""


def _draw_arrow_line(painter, p1, p2, label="", is_mask=False):
    color = QtGui.QColor("#69B3E7") if is_mask else QtGui.QColor("#B8C2D1")
    pen = QtGui.QPen(color)
    pen.setWidthF(2.2 if not is_mask else 1.7)
    if is_mask:
        pen.setStyle(QtCore.Qt.DashLine)
    painter.setPen(pen)
    painter.drawLine(p1, p2)

    dx = p2.x() - p1.x()
    dy = p2.y() - p1.y()
    length = math.hypot(dx, dy)
    if length < 6.0:
        return

    ux = dx / length
    uy = dy / length
    arrow_len = 10.0
    arrow_w = 5.0

    tip = p2
    left = QtCore.QPointF(
        tip.x() - ux * arrow_len - uy * arrow_w,
        tip.y() - uy * arrow_len + ux * arrow_w,
    )
    right = QtCore.QPointF(
        tip.x() - ux * arrow_len + uy * arrow_w,
        tip.y() - uy * arrow_len - ux * arrow_w,
    )
    poly = QtGui.QPolygonF([tip, left, right])
    painter.setBrush(color)
    painter.setPen(QtCore.Qt.NoPen)
    painter.drawPolygon(poly)

    if label:
        mid = QtCore.QPointF((p1.x() + p2.x()) * 0.5, (p1.y() + p2.y()) * 0.5)
        badge = QtCore.QRectF(mid.x() - 18, mid.y() - 9, 36, 18)
        painter.setBrush(QtGui.QColor(24, 27, 32, 220))
        painter.setPen(QtGui.QPen(color, 1.0))
        painter.drawRoundedRect(badge, 3, 3)
        painter.setPen(QtGui.QColor("#FFFFFF"))
        f_lbl = QtGui.QFont("Segoe UI", 8)
        f_lbl.setBold(True)
        painter.setFont(f_lbl)
        painter.drawText(badge, QtCore.Qt.AlignCenter, label)


def render_selected_nodes_thumbnail(out_png_path, width=1600, height=1100):
    if QtGui is None or QtCore is None:
        return False

    nodes_data = []
    edges = []
    sel = _get_clean_selected_nodes()
    sel_set = set(sel)
    for n in sel:
        try:
            cls = n.Class()
            w = float(n.screenWidth() or (16 if cls == "Dot" else 88))
            h = float(n.screenHeight() or (16 if cls == "Dot" else 26))
            bd_w = float(n["bdwidth"].value()) if cls == "BackdropNode" and "bdwidth" in n.knobs() else w
            bd_h = float(n["bdheight"].value()) if cls == "BackdropNode" and "bdheight" in n.knobs() else h
            bd_lbl = str(n["label"].value()) if "label" in n.knobs() else ""
            op_lbl = ""
            if cls == "Merge2" and "operation" in n.knobs():
                op_lbl = str(n["operation"].value())
            elif cls == "Shuffle2" and "in1" in n.knobs():
                op_lbl = str(n["in1"].value())

            nodes_data.append(
                {
                    "name": n.name(),
                    "cls": cls,
                    "x": float(n.xpos()),
                    "y": float(n.ypos()),
                    "w": bd_w if cls == "BackdropNode" else w,
                    "h": bd_h if cls == "BackdropNode" else h,
                    "label": bd_lbl,
                    "op": op_lbl,
                    "tile_color": _nuke_color_to_qcolor(
                        n["tile_color"].value() if "tile_color" in n.knobs() else 0
                    ),
                }
            )
            for i in range(n.inputs()):
                inp = n.input(i)
                if inp is not None and inp in sel_set:
                    edges.append((inp.name(), n.name(), i, cls))
        except Exception:
            pass

    if not nodes_data:
        img = QtGui.QImage(640, 400, QtGui.QImage.Format_ARGB32)
        img.fill(QtGui.QColor("#232529"))
        painter = QtGui.QPainter(img)
        painter.setPen(QtGui.QColor("#8C96A6"))
        painter.drawText(QtCore.QRect(0, 0, 640, 400), QtCore.Qt.AlignCenter, "NUKE GRAPH")
        painter.end()
        return img.save(out_png_path, "PNG")

    min_x = min(d["x"] for d in nodes_data)
    min_y = min(d["y"] for d in nodes_data)
    max_x = max(d["x"] + d["w"] for d in nodes_data)
    max_y = max(d["y"] + d["h"] for d in nodes_data)

    span_x = max(max_x - min_x, 120.0)
    span_y = max(max_y - min_y, 80.0)
    pad = 80.0

    scale = min((width - pad * 2) / span_x, (height - pad * 2) / span_y, 2.2)
    scale = max(scale, 0.45)

    canvas_w = int(max(width, span_x * scale + pad * 2))
    canvas_h = int(max(height, span_y * scale + pad * 2))
    canvas_w = min(canvas_w, 3200)
    canvas_h = min(canvas_h, 3200)

    scale = min((canvas_w - pad * 2) / span_x, (canvas_h - pad * 2) / span_y, 2.2)
    offset_x = (canvas_w - span_x * scale) * 0.5
    offset_y = (canvas_h - span_y * scale) * 0.5

    img = QtGui.QImage(canvas_w, canvas_h, QtGui.QImage.Format_ARGB32)
    img.fill(QtGui.QColor("#202226"))
    painter = QtGui.QPainter(img)
    painter.setRenderHint(QtGui.QPainter.Antialiasing, True)
    painter.setRenderHint(QtGui.QPainter.TextAntialiasing, True)

    grid_pen = QtGui.QPen(QtGui.QColor("#292C32"))
    grid_pen.setWidth(1)
    painter.setPen(grid_pen)
    for gx in range(0, canvas_w, 40):
        painter.drawLine(gx, 0, gx, canvas_h)
    for gy in range(0, canvas_h, 40):
        painter.drawLine(0, gy, canvas_w, gy)

    rect_map = {}
    for d in nodes_data:
        rx = offset_x + (d["x"] - min_x) * scale
        ry = offset_y + (d["y"] - min_y) * scale
        if d["cls"] == "Dot":
            rw = max(d["w"] * scale, 18.0)
            rh = max(d["h"] * scale, 18.0)
        elif d["cls"] == "BackdropNode":
            rw = max(d["w"] * scale, 120.0)
            rh = max(d["h"] * scale, 80.0)
        else:
            rw = max(d["w"] * scale, 124.0)
            rh = max(d["h"] * scale, 42.0)
        rect_map[d["name"]] = QtCore.QRectF(rx, ry, rw, rh)

    for d in nodes_data:
        if d["cls"] != "BackdropNode":
            continue
        r = rect_map[d["name"]]
        bd_col = d["tile_color"] or QtGui.QColor("#434A54")
        fill = QtGui.QColor(bd_col.red(), bd_col.green(), bd_col.blue(), 75)
        painter.setBrush(fill)
        painter.setPen(QtGui.QPen(bd_col.lighter(130), 2.0))
        painter.drawRoundedRect(r, 8.0, 8.0)

        bd_title = d["label"].strip() or d["name"]
        painter.setPen(QtGui.QColor("#E6EAF0"))
        f_bd = QtGui.QFont("Segoe UI", 12)
        f_bd.setBold(True)
        painter.setFont(f_bd)
        painter.drawText(r.adjusted(12, 8, -12, -8), QtCore.Qt.AlignLeft | QtCore.Qt.AlignTop, bd_title)

    for src_name, dst_name, inp_idx, dst_cls in edges:
        if src_name not in rect_map or dst_name not in rect_map:
            continue
        r1 = rect_map[src_name]
        r2 = rect_map[dst_name]

        dx = r2.center().x() - r1.center().x()
        dy = r2.center().y() - r1.center().y()

        if abs(dx) > abs(dy) * 1.4:
            p1 = QtCore.QPointF(r1.right() if dx > 0 else r1.left(), r1.center().y())
            p2 = QtCore.QPointF(r2.left() if dx > 0 else r2.right(), r2.center().y())
        else:
            p1 = QtCore.QPointF(r1.center().x(), r1.bottom() if dy >= 0 else r1.top())
            p2 = QtCore.QPointF(r2.center().x(), r2.top() if dy >= 0 else r2.bottom())

        port_lbl = _input_port_label(dst_cls, inp_idx)
        is_mask = port_lbl == "mask"
        _draw_arrow_line(painter, p1, p2, label=port_lbl, is_mask=is_mask)

    f_name = QtGui.QFont("Segoe UI", 10)
    f_name.setBold(True)
    f_cls = QtGui.QFont("Consolas", 8)

    for d in nodes_data:
        cls = d["cls"]
        if cls == "BackdropNode":
            continue
        r = rect_map[d["name"]]

        if cls == "Dot":
            painter.setBrush(QtGui.QColor("#8A95A5"))
            painter.setPen(QtGui.QPen(QtGui.QColor("#141619"), 2.0))
            painter.drawEllipse(r.center(), 8.0, 8.0)
            continue

        fill = d["tile_color"]
        if fill is None:
            if cls in ("Grade", "ColorCorrect", "HueCorrect", "Saturation"):
                fill = QtGui.QColor("#4B74A6")
            elif cls in ("Merge2", "Merge", "ChannelMerge", "Copy", "Premult", "Unpremult"):
                fill = QtGui.QColor("#476285")
            elif cls in ("Roto", "RotoPaint", "Keylight", "Cryptomatte", "Primatte3"):
                fill = QtGui.QColor("#548550")
            elif cls in ("Shuffle2", "Shuffle", "FrameHold", "Transform", "CornerPin2D", "Tracker4"):
                fill = QtGui.QColor("#8C6842")
            elif cls in ("Read", "Write"):
                fill = QtGui.QColor("#787346")
            else:
                fill = QtGui.QColor("#525864")

        painter.setBrush(fill)
        painter.setPen(QtGui.QPen(QtGui.QColor("#14161A"), 2.0))
        painter.drawRoundedRect(r, 6.0, 6.0)

        top_rect = QtCore.QRectF(r.left() + 6, r.top() + 3, r.width() - 12, r.height() * 0.52)
        bot_rect = QtCore.QRectF(r.left() + 6, r.top() + r.height() * 0.50, r.width() - 12, r.height() * 0.45)

        painter.setPen(QtGui.QColor("#FFFFFF"))
        painter.setFont(f_name)
        title_txt = f"{d['name']} ({d['op']})" if d["op"] else d["name"]
        painter.drawText(top_rect, QtCore.Qt.AlignCenter, title_txt[:24])

        painter.setPen(QtGui.QColor("#D6DEE8"))
        painter.setFont(f_cls)
        painter.drawText(bot_rect, QtCore.Qt.AlignCenter, f"[{cls}]")

    painter.end()
    return img.save(out_png_path, "PNG")


def render_code_thumbnail(out_png_path, title="Python Script", width=800, height=500):
    if QtGui is None or QtCore is None:
        return False
    img = QtGui.QImage(width, height, QtGui.QImage.Format_ARGB32)
    img.fill(QtGui.QColor("#1E222A"))
    painter = QtGui.QPainter(img)
    painter.setRenderHint(QtGui.QPainter.Antialiasing, True)

    header_rect = QtCore.QRectF(0, 0, width, 48)
    painter.fillRect(header_rect, QtGui.QColor("#2A303C"))
    painter.setPen(QtGui.QColor("#61AFEF"))
    f_badge = QtGui.QFont("Consolas", 13)
    f_badge.setBold(True)
    painter.setFont(f_badge)
    painter.drawText(header_rect.adjusted(18, 0, -18, 0), QtCore.Qt.AlignVCenter, ">>> PYTHON / NUKE API")

    painter.setPen(QtGui.QColor("#E5E9F0"))
    f_body = QtGui.QFont("Segoe UI", 16)
    f_body.setBold(True)
    painter.setFont(f_body)
    painter.drawText(
        QtCore.QRectF(24, 64, width - 48, height - 84),
        QtCore.Qt.AlignCenter | QtCore.Qt.TextWordWrap,
        title or "Python Script",
    )
    painter.end()
    return img.save(out_png_path, "PNG")


def insert_library_item(script_path, item_type="nodes"):
    if nuke is None:
        return "Nuke environment not available."
    if not os.path.isfile(script_path):
        raise FileNotFoundError(f"Script file not found: {script_path}")

    install_dag_tracker()

    with open(script_path, "r", encoding="utf-8", errors="replace") as f:
        content = f.read()

    selected_before = list(nuke.selectedNodes())
    active_node = selected_before[0] if selected_before else None

    if active_node is not None:
        insert_x = int(active_node.xpos())
        insert_y = int(active_node.ypos() + 110)
    elif _LAST_DAG_POS is not None:
        insert_x, insert_y = _LAST_DAG_POS
    else:
        try:
            cx, cy = nuke.center()
            insert_x, insert_y = int(cx), int(cy)
        except Exception:
            insert_x, insert_y = 0, 0

    undo = nuke.Undo()
    undo.begin("Insert Library Item")
    try:
        for n in nuke.selectedNodes():
            n.setSelected(False)

        if item_type == "python":
            exec_globals = {"nuke": nuke, "__name__": "__main__"}
            exec(compile(content, script_path, "exec"), exec_globals)
            new_nodes = list(nuke.selectedNodes())
            if new_nodes:
                min_x = min(n.xpos() for n in new_nodes)
                min_y = min(n.ypos() for n in new_nodes)
                dx = insert_x - min_x
                dy = insert_y - min_y
                for n in new_nodes:
                    n.setXYpos(int(n.xpos() + dx), int(n.ypos() + dy))
            return "Executed Python script."

        nuke.nodePaste(script_path)
        pasted = list(nuke.selectedNodes())
        if not pasted:
            return "No nodes pasted."

        non_backdrops = [n for n in pasted if n.Class() != "BackdropNode"]
        ref_nodes = non_backdrops if non_backdrops else pasted
        min_x = min(n.xpos() for n in ref_nodes)
        min_y = min(n.ypos() for n in ref_nodes)
        dx = insert_x - min_x
        dy = insert_y - min_y
        for n in pasted:
            n.setXYpos(int(n.xpos() + dx), int(n.ypos() + dy))

        if active_node is not None and ref_nodes:
            pasted_set = set(pasted)
            top_candidates = [
                n for n in ref_nodes
                if n.minInputs() > 0 and (n.input(0) is None or n.input(0) not in pasted_set)
            ]
            top_node = (
                min(top_candidates, key=lambda n: (n.ypos(), n.xpos()))
                if top_candidates
                else min(ref_nodes, key=lambda n: n.ypos())
            )

            bottom_candidates = [
                n for n in ref_nodes
                if not any(dep in pasted_set for dep in n.dependent(nuke.INPUTS | nuke.HIDDEN_INPUTS))
            ]
            bottom_node = (
                max(bottom_candidates, key=lambda n: (n.ypos(), -n.xpos()))
                if bottom_candidates
                else max(ref_nodes, key=lambda n: n.ypos())
            )

            downstream = []
            for dep in active_node.dependent(nuke.INPUTS):
                if dep in pasted_set:
                    continue
                for inp_idx in range(dep.inputs()):
                    if dep.input(inp_idx) == active_node:
                        downstream.append((dep, inp_idx))

            if top_node.minInputs() > 0:
                top_node.setInput(0, active_node)

            if bottom_node is not None:
                for dep_node, inp_idx in downstream:
                    dep_node.setInput(inp_idx, bottom_node)

        return f"Inserted {len(pasted)} node(s)."
    finally:
        undo.end()


def insert_item_into_nuke(item_record, lib_dir):
    script_file = item_record.get("script_file", "")
    script_path = os.path.join(lib_dir, "scripts", script_file)
    return insert_library_item(script_path, item_type=item_record.get("type", "nodes"))


def generate_ai_description(source_text, is_python=False, provider=None, proxy="", lang="en"):
    provider_cfg = provider or {}
    url = str(provider_cfg.get("url", "")).strip().rstrip("/")
    model = str(provider_cfg.get("model", "")).strip()
    api_key = str(provider_cfg.get("api_key", "")).strip()

    if not url or not model or not api_key:
        raise ValueError("Please configure AI Provider URL, Model, and API Key in Settings first.")

    endpoint = url if url.endswith("/chat/completions") else f"{url}/chat/completions"
    target_lang = "Russian" if lang == "ru" else "English"
    mode_label = "Python script" if is_python else "node graph"

    sys_prompt = (
        f"You are a senior Foundry Nuke VFX Compositing Supervisor. "
        f"Write a concise, practical 2-3 sentence description in {target_lang} explaining what this Nuke "
        f"{mode_label} does, what passes/operations it uses, and when to use it. "
        f"Do NOT include markdown headers, code blocks, or mentions of AI/APIs."
    )

    clean_src = sanitize_nk_text(source_text) if not is_python else source_text
    user_prompt = f"Analyze this Nuke {mode_label} snippet and write a clear description in {target_lang}:\n\n{clean_src[:6000]}"

    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": 0.3,
        "max_tokens": 600,
    }

    req = urllib.request.Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
            "User-Agent": "NukeScriptLibrary/2.2",
        },
        method="POST",
    )

    if proxy:
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({"http": proxy, "https": proxy})
        )
    else:
        opener = urllib.request.build_opener()

    with opener.open(req, timeout=25) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
        data = json.loads(raw)

    choices = data.get("choices", [])
    if not choices:
        raise RuntimeError("Empty response from AI provider.")
    msg = choices[0].get("message", {})
    text = (msg.get("content") or msg.get("reasoning_content") or "").strip()
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()
    return text
