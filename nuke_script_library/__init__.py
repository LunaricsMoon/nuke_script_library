# -*- coding: utf-8 -*-
"""
Nuke Script & Node Library Package
Entry point for Nuke menu registration and window launcher.
"""

import nuke

_LIBRARY_WINDOW = None


def show_library_window():
    global _LIBRARY_WINDOW
    from . import nuke_ops
    from . import ui

    nuke_ops.install_dag_tracker()
    if _LIBRARY_WINDOW is None:
        _LIBRARY_WINDOW = ui.ScriptLibraryWindow()
    _LIBRARY_WINDOW.show()
    _LIBRARY_WINDOW.raise_()
    _LIBRARY_WINDOW.activateWindow()
    return _LIBRARY_WINDOW


def register_menu():
    from . import nuke_ops

    nuke_ops.install_dag_tracker()
    menubar = nuke.menu("Nuke")
    lib_menu = menubar.addMenu("Script Library")
    lib_menu.addCommand("Open Script Library", show_library_window, "alt+l")

from . import properties_panel
properties_panel.register_favorites_panel()
