# -*- coding: utf-8 -*-
"""
Localization module for Nuke Script Library (English-only release).
"""

LANG_NAMES = {
    "en": "English",
}

LANGUAGES = {
    "en": {
        "title": "Nuke Script Library",
        "btn_add_nodes": "+ Add Selected Nodes",
        "btn_add_py": "+ Add Python Script",
        "btn_settings": "Settings & Cloud",
        "btn_about": "About",
        "btn_refresh": "Refresh",
        "grp_sources": "Sources (Multi-select)",
        "btn_import_cloud": "Copy to PC",
        "btn_import_confirm": "Copy Selected",
        "btn_import_cancel": "Cancel",
        "lbl_import_hint": "Check external items to copy into your local library:",
        "ph_search": "Search by name, tags, or description...",
        "tag_all": "Tag: All tags",
        "lbl_sort": "Sort:",
        "sort_newest": "Newest first",
        "sort_oldest": "Oldest first",
        "sort_az": "Name A -> Z",
        "sort_za": "Name Z -> A",
        "lbl_view": "View:",
        "view_table": "Table",
        "view_large": "Large Icons",
        "view_normal": "Normal Icons",
        "col_name": "Name",
        "col_type": "Type",
        "col_tags": "Tags",
        "col_date": "Date",
        "btn_insert": "Insert into Nuke Graph",
        "btn_edit": "Edit",
        "btn_delete": "Delete",
        "btn_fullscreen": "Full Screen",
        "lbl_no_preview": "No node preview image",
        "lbl_desc": "Description:",
        "lbl_tags": "Tags:",
        "dlg_add_nodes_title": "Add Nuke Nodes to Library",
        "dlg_add_py_title": "Add Python Script to Library",
        "dlg_edit_title": "Edit Library Item",
        "lbl_item_name": "Name:",
        "lbl_quick_tags": "Quick tags:",
        "lbl_tags_input": "Tags (comma-separated):",
        "btn_ai_desc": "Generate Description via AI",
        "btn_ai_generating": "Generating...",
        "btn_save": "Save",
        "btn_cancel": "Cancel",
        "dlg_settings_title": "Settings & Cloud Storage",
        "tab_storage": "Local & Cloud Links",
        "tab_ai": "AI API",
        "btn_save_settings": "Save Settings",
        "msg_ready": "Ready",
        "msg_inserted": "Inserted into Nuke",
        "msg_confirm_del": "Delete selected item?",
        "msg_no_selection": "Please select an item first.",
        "msg_no_nodes": "No nodes selected in Nuke Node Graph.",
    },
}


def get_available_languages():
    return [("en", "English")]


def get_supported_languages():
    return ["en"]


def get_language_display_name(lang_code):
    return "English"


def tr(key, lang="en"):
    en_dict = LANGUAGES.get("en", {})
    return en_dict.get(key, key)
