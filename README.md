# Nuke Script & Node Graph Library

![License](https://img.shields.io/badge/license-Apache--2.0-blue.svg)
![Nuke](https://img.shields.io/badge/Foundry%20Nuke-13%20%7C%2014%20%7C%2015%20%7C%2016%20%7C%2017-orange.svg)
![Python](https://img.shields.io/badge/Python-3.7%2B%20(PySide2%20%2F%20PySide6)-yellow.svg)
[![Support on Boosty](https://img.shields.io/badge/Support%20Author-Boosty-f15f2c.svg)](https://boosty.to/lunarics/donate)

A fast, modular **Node Graph & Python Script Library** for **Foundry Nuke** with node graph thumbnail previews, tag filtering, favorites synchronization, dockable Properties panel integration, AI-powered descriptions, and cloud sharing via Yandex Disk and Google Drive.

---

## Screenshots

| Main Library Window (`Alt+L`) | Dockable Properties Panel |
| :---: | :---: |
| ![Main Window](docs/screenshots/main_window.png) | ![Dockable Panel](docs/screenshots/dockable_panel.png) |

| Right Preview & Inspector Panel | Fullscreen Node Graph Preview |
| :---: | :---: |
| ![Right Panel](docs/screenshots/right_panel.png) | ![Graph Preview](docs/screenshots/graph_preview.png) |

| Settings & Cloud Sync |
| :---: |
| ![Settings & Cloud](docs/screenshots/settings_cloud.png) |

---

## Key Features

- **Save & Reuse Nuke Node Graphs (`.nk`)**: Capture selected nodes directly from the Node Graph with automatic DAG preview thumbnails.
- **Python Script Support (`.py`)**: Store, edit source code directly inside the plugin, and execute custom Python tools with `🐍 PY` visual badges.
- **Smart Node Graph Insertion**: Automatically inserts saved node setups directly beneath the currently selected node (and wires inputs/outputs) or at the last left-clicked position in the Node Graph.
- **Dockable Side Panel (`Script Library`)**: Compact dockable panel for quick search, `★ Favorites` filtering, and double-click insertion without leaving your workspace.
- **Multi-Source & Cloud Sync**: Combine up to 2 local library folders with up to 4 public cloud folders (Yandex Disk & Google Drive), plus one-click **Copy to PC** transfer with duplicate conflict resolution.
- **AI Description Generator**: Generate concise node setup descriptions in multiple languages (English, Russian, Chinese, Spanish, German, French, Japanese, Korean) using OpenAI-compatible APIs (Groq, DeepSeek, Mistral, OpenRouter, custom endpoints).
- **Clean & Studio Export (`.zip`)**: Export a clean default package for sharing or a pre-configured studio bundle with team settings.

---

## Installation

1. Download the latest release `.zip` from [Releases](https://github.com/LunaricsMoon/nuke_script_library/releases) (or clone this repository).
2. Extract the **`nuke_script_library`** folder into your `.nuke` directory:
   - **Windows:** `C:/Users/<username>/.nuke/nuke_script_library`
   - **macOS:** `/Users/<username>/.nuke/nuke_script_library`
   - **Linux:** `/home/<username>/.nuke/nuke_script_library`
3. Open (or create) your `~/.nuke/menu.py` file and add:

```python
import nuke_script_library
nuke_script_library.setup()
```

4. Restart Foundry Nuke. Open the library anytime with **`Alt+L`** or via the top menu **Scripts -> Nuke Script Library**, or dock the **Script Library** panel via **Windows -> Custom -> Script Library**.

Compatibility: Tested on Foundry Nuke 17.1v3 (Windows, PySide6) and supports Nuke 13–17 (PySide2 / PySide6).
---

## Cloud Backup & Multi-PC Sync via Virtual Drive

For maximum convenience and the safety of your script collection, you can install the **Yandex Disk** or **Google Drive for Desktop** client to mount your cloud storage as a regular drive on your computer:

1. Open **Settings & Cloud** inside the plugin and set a folder inside your mounted cloud drive (for example, `Y:\Nuke_Library` or `G:\My Drive\Nuke_Library`) as your **Local 1** or **Local 2** library folder.
2. Every node setup, Python script, and graph preview you save will be stored directly in the cloud—giving you automatic backups and instant sync across all your workstations.
3. Want to share your library with teammates or another studio machine? Simply share that cloud folder via a public link and paste it into the **Yandex Public URL** or **Google Public URL** fields in *Settings & Cloud* on any other PC.

---

## Author, Contact & Support

Created by **Leonid Gaganov (Lunarics)** — CG Compositor (keying, cleanup, shot assembly) & Nuke pipeline tool developer.

- **GitHub:** [github.com/LunaricsMoon](https://github.com/LunaricsMoon)
- **Telegram:** [@Lunarics](https://t.me/Lunarics) (questions, bug reports, and feature ideas)
- **Support / Send a Tip:** [boosty.to/lunarics/donate](https://boosty.to/lunarics/donate)

---

## License

Licensed under the [Apache License, Version 2.0](LICENSE).
