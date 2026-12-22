# -*- coding: utf-8 -*-
import os
import json
import copy
from .i18n import LANGUAGES

AUTHOR_INFO = {
    "name": "Nuke Script Library",
    "author": "Leonid Gaganov (Lunarics)",
    "version": "2.4.0",
    "license": "Apache-2.0",
    "telegram_url": "https://t.me/Lunarics",
    "telegram_handle": "@Lunarics",
    "github_url": "https://github.com/LunaricsMoon",
    "repo_url": "https://github.com/LunaricsMoon/nuke_script_library",
    "donate_url": "https://boosty.to/lunarics/donate",
    "boosty_url": "https://boosty.to/lunarics",
    "about_author_en": (
        "CG Compositor in Foundry Nuke (keying, cleanup, shot assembly) and developer of workflow tools & plugins."
    ),
    "description_en": (
        "Modular Node & Python Script Library for Foundry Nuke with visual thumbnails, "
        "smart branch insertion, AI-assisted descriptions, and Google Drive / Yandex Disk sync."
    ),
}

DEFAULT_PROVIDERS = [
    {
        "name": "Groq (openai/gpt-oss-120b)",
        "url": "https://api.groq.com/openai/v1",
        "model": "openai/gpt-oss-120b",
        "api_key": "",
    },
    {
        "name": "Groq (llama-3.1-8b-instant)",
        "url": "https://api.groq.com/openai/v1",
        "model": "llama-3.1-8b-instant",
        "api_key": "",
    },
    {
        "name": "DeepSeek (deepseek-chat)",
        "url": "https://api.deepseek.com/v1",
        "model": "deepseek-chat",
        "api_key": "",
    },
    {
        "name": "Mistral AI (codestral-latest)",
        "url": "https://api.mistral.ai/v1",
        "model": "codestral-latest",
        "api_key": "",
    },
    {
        "name": "Custom (OpenAI-Compatible)",
        "url": "",
        "model": "",
        "api_key": "",
    },
]

FORBIDDEN_ITEM_KEYS = {
    "ai_provider",
    "ai_model",
    "ai_url",
    "api_key",
    "prompt",
    "system_prompt",
    "ai_meta",
    "ai_generated_by",
    "_source",
    "_base_dir",
    "_source_key",
    "_source_dir",
}


def get_package_dir():
    return os.path.dirname(os.path.abspath(__file__))


def get_nuke_dir():
    return os.path.expanduser("~/.nuke")


def get_config_path():
    return os.path.join(get_nuke_dir(), "nuke_script_library_config.json")


def get_default_library_dir():
    return os.path.join(get_package_dir(), "library_data")


def ensure_library_dirs(lib_dir=None):
    target = lib_dir or get_default_library_dir()
    scripts_dir = os.path.join(target, "scripts")
    thumbs_dir = os.path.join(target, "thumbs")
    os.makedirs(target, exist_ok=True)
    os.makedirs(scripts_dir, exist_ok=True)
    os.makedirs(thumbs_dir, exist_ok=True)
    return target, scripts_dir, thumbs_dir


def sanitize_providers(raw_providers):
    result = []
    if isinstance(raw_providers, list):
        for entry in raw_providers:
            if isinstance(entry, dict) and entry.get("name"):
                result.append(
                    {
                        "name": str(entry.get("name", "")).strip(),
                        "url": str(entry.get("url", "")).strip(),
                        "model": str(entry.get("model", "")).strip(),
                        "api_key": str(entry.get("api_key", "")).strip(),
                    }
                )
    if not result:
        result = copy.deepcopy(DEFAULT_PROVIDERS)
    return result


def get_clean_default_config():
    return {
        "language": "en",
        "view_mode": "table",
        "props_view_mode": "table",
        "props_only_fav": False,
        "library_dir": get_default_library_dir(),
        "local_1_name": "Local",
        "library_dir_2": "",
        "local_2_name": "Local 2",
        "selected_provider": "Groq (openai/gpt-oss-120b)",
        "providers": copy.deepcopy(DEFAULT_PROVIDERS),
        "proxy": "",
        "proxy_url": "",
        "yandex_public_url": "",
        "yandex_link_1_name": "Yandex 1",
        "yandex_public_url_2": "",
        "yandex_link_2_name": "Yandex 2",
        "google_public_url": "",
        "google_link_1_name": "Google 1",
        "google_public_url_2": "",
        "google_link_2_name": "Google 2",
        "enabled_sources": ["local"],
        "favorite_ids": [],
        "unfavorited_ids": [],
    }


def load_config():
    cfg_path = get_config_path()
    default_cfg = get_clean_default_config()

    if os.path.isfile(cfg_path):
        try:
            with open(cfg_path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                default_cfg.update(loaded)
        except Exception:
            pass

    raw_provs = default_cfg.get("providers") or default_cfg.get("ai_providers")
    sanitized = sanitize_providers(raw_provs)
    default_cfg["providers"] = sanitized
    default_cfg["ai_providers"] = sanitized

    px = str(default_cfg.get("proxy") or default_cfg.get("proxy_url") or "").strip()
    default_cfg["proxy"] = px
    default_cfg["proxy_url"] = px

    default_cfg["language"] = "en"

    if not default_cfg.get("library_dir"):
        default_cfg["library_dir"] = get_default_library_dir()
    return default_cfg


def save_config(cfg):
    cfg_path = get_config_path()
    clean_cfg = dict(cfg) if isinstance(cfg, dict) else load_config()
    raw_provs = clean_cfg.get("providers") or clean_cfg.get("ai_providers")
    sanitized = sanitize_providers(raw_provs)
    clean_cfg["providers"] = sanitized
    clean_cfg["ai_providers"] = sanitized

    px = str(clean_cfg.get("proxy") or clean_cfg.get("proxy_url") or "").strip()
    clean_cfg["proxy"] = px
    clean_cfg["proxy_url"] = px
    clean_cfg["language"] = "en"

    os.makedirs(os.path.dirname(cfg_path), exist_ok=True)
    with open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(clean_cfg, f, ensure_ascii=False, indent=2)


def _normalize_tags_list(raw_tags):
    if not raw_tags:
        return []
    if isinstance(raw_tags, str):
        parts = [t.strip().lstrip("#") for t in raw_tags.split(",")]
        return [p for p in parts if p]
    if isinstance(raw_tags, (list, tuple)):
        str_items = [str(x) for x in raw_tags]
        if len(str_items) > 1 and all(len(s) <= 1 for s in str_items):
            joined = "".join(str_items)
            parts = [t.strip().lstrip("#") for t in joined.split(",")]
            return [p for p in parts if p]
        result = []
        for item in str_items:
            for sub in item.split(","):
                cleaned = sub.strip().lstrip("#")
                if cleaned and cleaned not in result:
                    result.append(cleaned)
        return result
    return []


def sanitize_item_record(item):
    if not isinstance(item, dict):
        return None
    clean = {}
    for k, v in item.items():
        if k in FORBIDDEN_ITEM_KEYS or str(k).startswith("_"):
            continue
        clean[k] = v
    if not clean.get("id") or not clean.get("title"):
        return None
    clean.setdefault("type", "nodes")
    clean["tags"] = _normalize_tags_list(clean.get("tags", []))
    clean.setdefault("description", "")
    clean.setdefault("script_file", "")
    clean.setdefault("thumb_file", "")
    clean.setdefault("created_at", "")
    clean.setdefault("updated_at", "")
    clean["favorite"] = bool(clean.get("favorite", False))
    return clean


def load_manifest(lib_dir=None):
    target_dir, _, _ = ensure_library_dirs(lib_dir)
    manifest_path = os.path.join(target_dir, "manifest.json")
    items = []
    needs_rewrite = False

    if os.path.isfile(manifest_path):
        try:
            with open(manifest_path, "r", encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, list):
                raw_items = raw
                needs_rewrite = True
            elif isinstance(raw, dict):
                raw_items = raw.get("items", [])
                if not isinstance(raw_items, list):
                    raw_items = []
                    needs_rewrite = True
            else:
                raw_items = []
                needs_rewrite = True

            for entry in raw_items:
                cleaned = sanitize_item_record(entry)
                if cleaned:
                    items.append(cleaned)
                else:
                    needs_rewrite = True
        except Exception:
            items = []

    manifest = {"version": 2, "items": items}
    if needs_rewrite or not os.path.isfile(manifest_path):
        save_manifest(manifest, target_dir)
    return manifest


def save_manifest(manifest, lib_dir=None):
    target_dir, _, _ = ensure_library_dirs(lib_dir)
    manifest_path = os.path.join(target_dir, "manifest.json")
    raw_items = []
    if isinstance(manifest, dict):
        raw_items = manifest.get("items", [])
    elif isinstance(manifest, list):
        raw_items = manifest

    clean_items = []
    for entry in raw_items:
        cleaned = sanitize_item_record(entry)
        if cleaned:
            clean_items.append(cleaned)

    payload = {"version": 2, "items": clean_items}
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    return payload
