import os
import re
import json
import uuid
import shutil
import tempfile
import urllib.request
import urllib.parse
import urllib.error
from concurrent.futures import ThreadPoolExecutor

from .config import (
    ensure_library_dirs,
    load_manifest,
    save_manifest,
    sanitize_item_record,
)

_SESSION_CACHE = {}

def clear_session_cache():
    _SESSION_CACHE.clear()

def _http_json(url, method="GET", headers=None, data=None, timeout=25):
    req_headers = {"Accept": "application/json", "User-Agent": "Mozilla/5.0"}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
        return json.loads(raw) if raw.strip() else {}

def _http_download(url, dest_path, headers=None, timeout=40):
    req_headers = {"User-Agent": "Mozilla/5.0"}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp, open(dest_path, "wb") as out:
        shutil.copyfileobj(resp, out)

def _http_upload_put(url, file_path, headers=None, timeout=40):
    with open(file_path, "rb") as f:
        body = f.read()
    req_headers = {"Content-Type": "application/octet-stream"}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, data=body, headers=req_headers, method="PUT")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        resp.read()

def validate_manifest_structure(manifest):
    if not isinstance(manifest, dict):
        return False
    items = manifest.get("items")
    if not isinstance(items, list):
        return False
    return True

def find_duplicate_titles(local_items, incoming_items):
    local_titles = {}
    for item in local_items:
        if isinstance(item, dict):
            t = str(item.get("title", "")).strip().lower()
            if t:
                local_titles[t] = item
    duplicates = []
    for inc in incoming_items:
        if isinstance(inc, dict):
            t_orig = str(inc.get("title", "")).strip()
            t_low = t_orig.lower()
            if t_low and t_low in local_titles:
                if local_titles[t_low].get("id") != inc.get("id"):
                    duplicates.append(t_orig)
    return duplicates

def _make_unique_title(base_title, existing_titles_lower):
    idx = 1
    while True:
        candidate = f"{base_title} (Cloud {idx})"
        if candidate.lower() not in existing_titles_lower:
            return candidate
        idx += 1

def merge_library_records(
    local_dir,
    incoming_manifest,
    source_scripts_dir,
    source_thumbs_dir,
    conflict_mode="rename",
):
    target_dir, dst_scripts, dst_thumbs = ensure_library_dirs(local_dir)
    manifest = load_manifest(target_dir)
    local_items = manifest.get("items", [])

    by_id = {it["id"]: it for it in local_items if isinstance(it, dict) and it.get("id")}
    by_title = {
        str(it.get("title", "")).strip().lower(): it
        for it in local_items
        if isinstance(it, dict) and str(it.get("title", "")).strip()
    }
    all_titles_lower = set(by_title.keys())

    incoming_list = []
    if isinstance(incoming_manifest, dict):
        incoming_list = incoming_manifest.get("items", [])
    elif isinstance(incoming_manifest, list):
        incoming_list = incoming_manifest

    added = 0
    overwritten = 0
    skipped = 0

    for raw_item in incoming_list:
        clean = sanitize_item_record(raw_item)
        if not clean:
            continue

        title_orig = str(clean.get("title", "")).strip()
        title_low = title_orig.lower()
        item_id = clean["id"]

        target_item = None
        if item_id in by_id:
            target_item = by_id[item_id]
            overwritten += 1
        elif title_low in by_title:
            if conflict_mode == "skip":
                skipped += 1
                continue
            elif conflict_mode == "overwrite":
                target_item = by_title[title_low]
                clean["id"] = target_item["id"]
                overwritten += 1
            else:
                new_title = _make_unique_title(title_orig, all_titles_lower)
                clean["title"] = new_title
                clean["id"] = uuid.uuid4().hex[:12]
                all_titles_lower.add(new_title.lower())
                added += 1
        else:
            all_titles_lower.add(title_low)
            added += 1

        src_scr_name = clean.get("script_file", "")
        if src_scr_name:
            src_scr_path = os.path.join(source_scripts_dir, src_scr_name)
            if os.path.isfile(src_scr_path):
                ext = os.path.splitext(src_scr_name)[1] or (".py" if clean.get("type") == "python" else ".nk")
                dst_scr_name = f"{clean['id']}{ext}"
                shutil.copy2(src_scr_path, os.path.join(dst_scripts, dst_scr_name))
                clean["script_file"] = dst_scr_name

        src_th_name = clean.get("thumb_file", "")
        if src_th_name:
            src_th_path = os.path.join(source_thumbs_dir, src_th_name)
            if os.path.isfile(src_th_path):
                dst_th_name = f"{clean['id']}.png"
                shutil.copy2(src_th_path, os.path.join(dst_thumbs, dst_th_name))
                clean["thumb_file"] = dst_th_name

        if target_item is not None:
            idx = local_items.index(target_item)
            local_items[idx] = clean
            by_id[clean["id"]] = clean
            by_title[str(clean["title"]).strip().lower()] = clean
        else:
            local_items.append(clean)
            by_id[clean["id"]] = clean
            by_title[str(clean["title"]).strip().lower()] = clean

    save_manifest({"version": 2, "items": local_items}, target_dir)
    return {"added": added, "overwritten": overwritten, "skipped": skipped}

# ===================== YANDEX DISK =====================

def yandex_check_token(token):
    if not token:
        raise ValueError("Yandex OAuth token is empty.")
    headers = {"Authorization": f"OAuth {token.strip()}"}
    data = _http_json("https://cloud-api.yandex.net/v1/disk", headers=headers)
    user = data.get("user", {})
    return user.get("display_name") or user.get("login") or "Yandex Disk Connected"

def _yandex_mkdir(headers, remote_path):
    enc = urllib.parse.quote(remote_path)
    url = f"https://cloud-api.yandex.net/v1/disk/resources?path={enc}"
    try:
        _http_json(url, method="PUT", headers=headers)
    except urllib.error.HTTPError as e:
        if e.code != 409:
            raise

def _yandex_upload_file(headers, local_path, remote_path):
    enc = urllib.parse.quote(remote_path)
    url = f"https://cloud-api.yandex.net/v1/disk/resources/upload?path={enc}&overwrite=true"
    info = _http_json(url, method="GET", headers=headers)
    href = info.get("href")
    if href:
        _http_upload_put(href, local_path)

def _yandex_download_file(headers, remote_path, local_path):
    enc = urllib.parse.quote(remote_path)
    url = f"https://cloud-api.yandex.net/v1/disk/resources/download?path={enc}"
    info = _http_json(url, method="GET", headers=headers)
    href = info.get("href")
    if href:
        _http_download(href, local_path)

def yandex_sync_up(token, local_dir, remote_folder="/Nuke_Script_Library"):
    headers = {"Authorization": f"OAuth {token.strip()}"}
    remote_folder = "/" + remote_folder.strip("/")
    _yandex_mkdir(headers, remote_folder)
    _yandex_mkdir(headers, f"{remote_folder}/scripts")
    _yandex_mkdir(headers, f"{remote_folder}/thumbs")

    target_dir, scripts_dir, thumbs_dir = ensure_library_dirs(local_dir)
    manifest = load_manifest(target_dir)

    tasks = []
    for item in manifest.get("items", []):
        sf = item.get("script_file", "")
        if sf and os.path.isfile(os.path.join(scripts_dir, sf)):
            tasks.append((os.path.join(scripts_dir, sf), f"{remote_folder}/scripts/{sf}"))
        tf = item.get("thumb_file", "")
        if tf and os.path.isfile(os.path.join(thumbs_dir, tf)):
            tasks.append((os.path.join(thumbs_dir, tf), f"{remote_folder}/thumbs/{tf}"))

    if tasks:
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(lambda pair: _yandex_upload_file(headers, pair[0], pair[1]), tasks))

    manifest_path = os.path.join(target_dir, "manifest.json")
    _yandex_upload_file(headers, manifest_path, f"{remote_folder}/manifest.json")
    clear_session_cache()
    return len(manifest.get("items", []))

def yandex_fetch_to_temp(token, remote_folder="/Nuke_Script_Library", use_cache=True):
    cache_key = ("yandex_acc", token.strip(), remote_folder.strip())
    if use_cache and cache_key in _SESSION_CACHE:
        c_dir, c_man = _SESSION_CACHE[cache_key]
        if os.path.isfile(os.path.join(c_dir, "manifest.json")):
            return c_dir, c_man

    headers = {"Authorization": f"OAuth {token.strip()}"}
    remote_folder = "/" + remote_folder.strip("/")
    tmp_dir = tempfile.mkdtemp(prefix="nuke_lib_yd_")
    _, tmp_scripts, tmp_thumbs = ensure_library_dirs(tmp_dir)

    manifest_local = os.path.join(tmp_dir, "manifest.json")
    _yandex_download_file(headers, f"{remote_folder}/manifest.json", manifest_local)
    manifest = load_manifest(tmp_dir)

    tasks = []
    for item in manifest.get("items", []):
        sf = item.get("script_file", "")
        if sf:
            tasks.append((f"{remote_folder}/scripts/{sf}", os.path.join(tmp_scripts, sf)))
        tf = item.get("thumb_file", "")
        if tf:
            tasks.append((f"{remote_folder}/thumbs/{tf}", os.path.join(tmp_thumbs, tf)))

    def _dl_worker(pair):
        try:
            _yandex_download_file(headers, pair[0], pair[1])
        except Exception:
            pass

    if tasks:
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(_dl_worker, tasks))

    _SESSION_CACHE[cache_key] = (tmp_dir, manifest)
    return tmp_dir, manifest

def yandex_public_fetch_to_temp(public_url, use_cache=True):
    clean_url = public_url.strip()
    if not clean_url:
        raise ValueError("Yandex public URL is empty.")
    cache_key = ("yandex_link", clean_url)
    if use_cache and cache_key in _SESSION_CACHE:
        c_dir, c_man = _SESSION_CACHE[cache_key]
        if os.path.isfile(os.path.join(c_dir, "manifest.json")):
            return c_dir, c_man

    pub_enc = urllib.parse.quote(clean_url, safe="")
    tmp_dir = tempfile.mkdtemp(prefix="nuke_lib_yd_pub_")
    _, tmp_scripts, tmp_thumbs = ensure_library_dirs(tmp_dir)

    # Check root resource metadata first (handles both direct folder and nested Nuke_Script_Library folder)
    meta_url = f"https://cloud-api.yandex.net/v1/disk/public/resources?public_key={pub_enc}&limit=200"
    meta = _http_json(meta_url)
    base_prefix = ""
    embedded_items = meta.get("_embedded", {}).get("items", [])
    names_in_root = {it.get("name"): it for it in embedded_items if isinstance(it, dict)}

    if "manifest.json" not in names_in_root:
        # Look for a subfolder containing manifest.json (e.g. Nuke_Script_Library)
        for name, entry in names_in_root.items():
            if entry.get("type") == "dir":
                sub_path = "/" + name.strip("/")
                try:
                    sub_meta = _http_json(
                        f"https://cloud-api.yandex.net/v1/disk/public/resources?public_key={pub_enc}&path={urllib.parse.quote(sub_path)}&limit=200"
                    )
                    sub_names = {it.get("name") for it in sub_meta.get("_embedded", {}).get("items", []) if isinstance(it, dict)}
                    if "manifest.json" in sub_names:
                        base_prefix = sub_path
                        break
                except Exception:
                    pass

    m_path = urllib.parse.quote(f"{base_prefix}/manifest.json")
    m_url = f"https://cloud-api.yandex.net/v1/disk/public/resources/download?public_key={pub_enc}&path={m_path}"
    info = _http_json(m_url)
    href = info.get("href")
    if not href:
        raise RuntimeError("manifest.json not found in Yandex public link.")
    _http_download(href, os.path.join(tmp_dir, "manifest.json"))
    manifest = load_manifest(tmp_dir)

    tasks = []
    for item in manifest.get("items", []):
        sf = item.get("script_file", "")
        if sf:
            tasks.append((f"{base_prefix}/scripts/{sf}", os.path.join(tmp_scripts, sf)))
        tf = item.get("thumb_file", "")
        if tf:
            tasks.append((f"{base_prefix}/thumbs/{tf}", os.path.join(tmp_thumbs, tf)))

    def _pub_dl(pair):
        rem_p, loc_p = pair
        try:
            u = f"https://cloud-api.yandex.net/v1/disk/public/resources/download?public_key={pub_enc}&path={urllib.parse.quote(rem_p)}"
            d_info = _http_json(u)
            if d_info.get("href"):
                _http_download(d_info["href"], loc_p)
        except Exception:
            pass

    if tasks:
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(_pub_dl, tasks))

    _SESSION_CACHE[cache_key] = (tmp_dir, manifest)
    return tmp_dir, manifest

# ===================== GOOGLE DRIVE =====================

def google_check_token(token):
    if not token:
        raise ValueError("Google OAuth token is empty.")
    headers = {"Authorization": f"Bearer {token.strip()}"}
    data = _http_json("https://www.googleapis.com/drive/v3/about?fields=user", headers=headers)
    user = data.get("user", {})
    return user.get("displayName") or user.get("emailAddress") or "Google Drive Connected"

def _gdrive_find_or_create_folder(headers, name, parent_id=None):
    q = f"name='{name}' and mimeType='application/vnd.google-apps.folder' and trashed=false"
    if parent_id:
        q += f" and '{parent_id}' in parents"
    url = f"https://www.googleapis.com/drive/v3/files?q={urllib.parse.quote(q)}&fields=files(id,name)"
    res = _http_json(url, headers=headers)
    files = res.get("files", [])
    if files:
        return files[0]["id"]

    meta = {"name": name, "mimeType": "application/vnd.google-apps.folder"}
    if parent_id:
        meta["parents"] = [parent_id]
    created = _http_json(
        "https://www.googleapis.com/drive/v3/files",
        method="POST",
        headers={**headers, "Content-Type": "application/json"},
        data=json.dumps(meta).encode("utf-8"),
    )
    return created["id"]

def _gdrive_list_folder_map(headers, parent_id):
    q = f"'{parent_id}' in parents and trashed=false"
    url = f"https://www.googleapis.com/drive/v3/files?q={urllib.parse.quote(q)}&pageSize=1000&fields=files(id,name)"
    res = _http_json(url, headers=headers)
    return {f["name"]: f["id"] for f in res.get("files", []) if "name" in f and "id" in f}

def _gdrive_upload_file(headers, local_path, filename, parent_id, existing_id=None):
    with open(local_path, "rb") as f:
        content = f.read()

    if existing_id:
        up_url = f"https://www.googleapis.com/upload/drive/v3/files/{existing_id}?uploadType=media"
        req = urllib.request.Request(
            up_url,
            data=content,
            headers={**headers, "Content-Type": "application/octet-stream"},
            method="PATCH",
        )
        with urllib.request.urlopen(req, timeout=40) as resp:
            resp.read()
    else:
        boundary = "----NukeScriptLibBoundary"
        meta = json.dumps({"name": filename, "parents": [parent_id]}).encode("utf-8")
        body = (
            f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n".encode("utf-8")
            + meta
            + f"\r\n--{boundary}\r\nContent-Type: application/octet-stream\r\n\r\n".encode("utf-8")
            + content
            + f"\r\n--{boundary}--\r\n".encode("utf-8")
        )
        up_url = "https://www.googleapis.com/upload/drive/v3/files?uploadType=multipart"
        req = urllib.request.Request(
            up_url,
            data=body,
            headers={**headers, "Content-Type": f"multipart/related; boundary={boundary}"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=40) as resp:
            resp.read()

def google_sync_up(token, local_dir, folder_name="Nuke_Script_Library"):
    headers = {"Authorization": f"Bearer {token.strip()}"}
    root_id = _gdrive_find_or_create_folder(headers, folder_name.strip() or "Nuke_Script_Library")
    scripts_id = _gdrive_find_or_create_folder(headers, "scripts", root_id)
    thumbs_id = _gdrive_find_or_create_folder(headers, "thumbs", root_id)

    root_map = _gdrive_list_folder_map(headers, root_id)
    scripts_map = _gdrive_list_folder_map(headers, scripts_id)
    thumbs_map = _gdrive_list_folder_map(headers, thumbs_id)

    target_dir, scripts_dir, thumbs_dir = ensure_library_dirs(local_dir)
    manifest = load_manifest(target_dir)

    tasks = []
    for item in manifest.get("items", []):
        sf = item.get("script_file", "")
        if sf and os.path.isfile(os.path.join(scripts_dir, sf)):
            tasks.append((os.path.join(scripts_dir, sf), sf, scripts_id, scripts_map.get(sf)))
        tf = item.get("thumb_file", "")
        if tf and os.path.isfile(os.path.join(thumbs_dir, tf)):
            tasks.append((os.path.join(thumbs_dir, tf), tf, thumbs_id, thumbs_map.get(tf)))

    if tasks:
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(lambda t: _gdrive_upload_file(headers, t[0], t[1], t[2], t[3]), tasks))

    _gdrive_upload_file(
        headers,
        os.path.join(target_dir, "manifest.json"),
        "manifest.json",
        root_id,
        root_map.get("manifest.json"),
    )
    clear_session_cache()
    return len(manifest.get("items", []))

def google_fetch_to_temp(token, folder_name="Nuke_Script_Library", use_cache=True):
    cache_key = ("google_acc", token.strip(), folder_name.strip())
    if use_cache and cache_key in _SESSION_CACHE:
        c_dir, c_man = _SESSION_CACHE[cache_key]
        if os.path.isfile(os.path.join(c_dir, "manifest.json")):
            return c_dir, c_man

    headers = {"Authorization": f"Bearer {token.strip()}"}
    root_id = _gdrive_find_or_create_folder(headers, folder_name.strip() or "Nuke_Script_Library")
    scripts_id = _gdrive_find_or_create_folder(headers, "scripts", root_id)
    thumbs_id = _gdrive_find_or_create_folder(headers, "thumbs", root_id)

    root_map = _gdrive_list_folder_map(headers, root_id)
    scripts_map = _gdrive_list_folder_map(headers, scripts_id)
    thumbs_map = _gdrive_list_folder_map(headers, thumbs_id)

    m_id = root_map.get("manifest.json")
    if not m_id:
        raise RuntimeError("manifest.json not found in Google Drive folder.")

    tmp_dir = tempfile.mkdtemp(prefix="nuke_lib_gd_")
    _, tmp_scripts, tmp_thumbs = ensure_library_dirs(tmp_dir)
    _http_download(
        f"https://www.googleapis.com/drive/v3/files/{m_id}?alt=media",
        os.path.join(tmp_dir, "manifest.json"),
        headers=headers,
    )
    manifest = load_manifest(tmp_dir)

    tasks = []
    for item in manifest.get("items", []):
        sf = item.get("script_file", "")
        if sf and sf in scripts_map:
            tasks.append((scripts_map[sf], os.path.join(tmp_scripts, sf)))
        tf = item.get("thumb_file", "")
        if tf and tf in thumbs_map:
            tasks.append((thumbs_map[tf], os.path.join(tmp_thumbs, tf)))

    def _gd_dl(pair):
        fid, dst = pair
        try:
            _http_download(f"https://www.googleapis.com/drive/v3/files/{fid}?alt=media", dst, headers=headers)
        except Exception:
            pass

    if tasks:
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(_gd_dl, tasks))

    _SESSION_CACHE[cache_key] = (tmp_dir, manifest)
    return tmp_dir, manifest

def _gdrive_scrape_public_folder(folder_id):
    """
    Parses public Google Drive folder HTML (embeddedview) to extract {filename: file_id}
    without requiring an OAuth token.
    """
    url = f"https://drive.google.com/embeddedfolderview?id={folder_id}#list"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=25) as resp:
        html = resp.read().decode("utf-8", errors="replace")

    entries = {}
    # Match entry-<id> blocks with entry-title
    for m in re.finditer(r'id="entry-([a-zA-Z0-9_-]{15,})".*?class="flip-entry-title"[^>]*>([^<]+)<', html, re.S):
        fid = m.group(1).strip()
        fname = m.group(2).strip()
        entries[fname] = fid
    if not entries:
        for m in re.finditer(r'/file/d/([a-zA-Z0-9_-]{15,})/[^"]*"[^>]*>([^<]+)<', html):
            fid = m.group(1).strip()
            fname = m.group(2).strip()
            if fname:
                entries[fname] = fid
    return entries

def google_public_fetch_to_temp(public_url, use_cache=True):
    url = public_url.strip()
    if not url:
        raise ValueError("Google public link is empty.")
    cache_key = ("google_link", url)
    if use_cache and cache_key in _SESSION_CACHE:
        c_dir, c_man = _SESSION_CACHE[cache_key]
        if os.path.isfile(os.path.join(c_dir, "manifest.json")):
            return c_dir, c_man

    tmp_dir = tempfile.mkdtemp(prefix="nuke_lib_gd_pub_")
    _, tmp_scripts, tmp_thumbs = ensure_library_dirs(tmp_dir)

    # Case 1: Public Folder Link (https://drive.google.com/drive/folders/<ID>)
    folder_match = re.search(r'/folders/([a-zA-Z0-9_-]{15,})', url)
    if folder_match:
        root_fid = folder_match.group(1)
        root_entries = _gdrive_scrape_public_folder(root_fid)

        # If user shared parent folder containing Nuke_Script_Library, descend into it
        if "manifest.json" not in root_entries and "Nuke_Script_Library" in root_entries:
            root_fid = root_entries["Nuke_Script_Library"]
            root_entries = _gdrive_scrape_public_folder(root_fid)

        m_fid = root_entries.get("manifest.json")
        if not m_fid:
            raise RuntimeError("manifest.json not found in public Google Drive folder.")

        _http_download(
            f"https://drive.google.com/uc?export=download&id={m_fid}",
            os.path.join(tmp_dir, "manifest.json"),
        )
        manifest = load_manifest(tmp_dir)

        scripts_entries = _gdrive_scrape_public_folder(root_entries["scripts"]) if "scripts" in root_entries else {}
        thumbs_entries = _gdrive_scrape_public_folder(root_entries["thumbs"]) if "thumbs" in root_entries else {}

        tasks = []
        for item in manifest.get("items", []):
            sf = item.get("script_file", "")
            if sf and sf in scripts_entries:
                tasks.append((scripts_entries[sf], os.path.join(tmp_scripts, sf)))
            tf = item.get("thumb_file", "")
            if tf and tf in thumbs_entries:
                tasks.append((thumbs_entries[tf], os.path.join(tmp_thumbs, tf)))

        def _pub_gd_dl(pair):
            fid, dst = pair
            try:
                _http_download(f"https://drive.google.com/uc?export=download&id={fid}", dst)
            except Exception:
                pass

        if tasks:
            with ThreadPoolExecutor(max_workers=8) as pool:
                list(pool.map(_pub_gd_dl, tasks))

        _SESSION_CACHE[cache_key] = (tmp_dir, manifest)
        return tmp_dir, manifest

    # Case 2: Direct link to manifest.json file
    if "/file/d/" in url:
        fid = url.split("/file/d/")[1].split("/")[0]
        dl_url = f"https://drive.google.com/uc?export=download&id={fid}"
    elif "id=" in url:
        fid = url.split("id=")[1].split("&")[0]
        dl_url = f"https://drive.google.com/uc?export=download&id={fid}"
    else:
        dl_url = url

    _http_download(dl_url, os.path.join(tmp_dir, "manifest.json"))
    manifest = load_manifest(tmp_dir)
    _SESSION_CACHE[cache_key] = (tmp_dir, manifest)
    return tmp_dir, manifest
