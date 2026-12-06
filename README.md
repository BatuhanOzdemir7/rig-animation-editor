# Cutout Studio

Cutout Studio is a desktop 2D cut-out rigging and animation tool for quickly producing character scenes and multi-scene episodes. It uses Python 3.10+, PyQt6, Pillow, NumPy, SciPy, and ImageIO.

## Features

- Automatic human rig template with independent eyes, limbs, hands, and feet.
- Character library with expression variants, emotion sets, pose presets, one-shot mirroring, pivot editing, and a joint splitter.
- MS Paint white-background removal with an adjustable tolerance.
- Scene outliner, character sorting groups, props, backgrounds, attachable objects, transform handles, and keyframe timeline.
- Linear, ease, overshoot, and step interpolation, onion skin, and undo/redo.
- Procedural locomotion baking, audio-driven lip sync, microphone dubbing, waveform clips, pitch shift, and audio playback synchronization.
- Episode graph, script lines, subtitles, camera presets, per-scene undo, and multi-scene MP4 rendering.
- MP4, GIF, and transparent PNG sequence export. `imageio-ffmpeg` supplies the FFmpeg binary used by the application.
- Turkish and English JSON localization, with runtime discovery for additional locale files.
- Project workspaces with copied assets and autosave crash recovery.

## Install and Run

Use Python 3.10 or newer. Create a virtual environment and install the listed dependencies:

```bash
python -m venv .venv
```

On Windows:

```powershell
.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python main.py
```

On macOS or Linux:

```bash
source .venv/bin/activate
python -m pip install -r requirements.txt
python main.py
```

No separate FFmpeg installation is needed for exports. Microphone recording requires an available input device and operating-system permission.

## Quick Start

1. In **Character Workshop**, select a rig slot and import PNG or JPG artwork. Add variants to facial and hand slots as needed.
2. Set pivots, remove white backgrounds, mirror a part once, and save the character to the library.
3. In **Scene & Animation**, add library characters, backgrounds, or props. Arrange their layers and add transform or expression keys on the timeline.
4. In **Episode & Script Studio**, add scenes and script lines, record or load dialogue, set actions and subtitles, then preview the scene.
5. Save the project or episode. Workspaces are organized under `projects/<project-slug>/` with their local media and export folders.
6. Export a scene or render the ordered episode graph to an MP4 file.

`Ctrl+Z` undoes the last change, `Ctrl+Y` and `Ctrl+Shift+Z` redo it, the arrow keys nudge the selected item, the mouse wheel zooms, and middle-button drag pans the canvas. `Ctrl+0` resets the camera.

## Standalone Build

Install the optional build dependency and produce a windowed executable:

```bash
python -m pip install ".[build]"
python build.py
```

PyInstaller writes the executable to `dist/`. Locale JSON files and the bundled ImageIO FFmpeg binary are included in the build.

## Add a Language

1. Copy `locales/en.json` to `locales/de.json`.
2. Change `_meta` to `{"code": "de", "name": "Deutsch"}`.
3. Translate the values while keeping the same dotted-key structure and format placeholders such as `{path}` and `{frame}` intact.
4. Start or restart Cutout Studio. Source builds discover `locales/*.json`; standalone builds also scan a `locales/` folder beside the executable and the user's CutoutStudio data directory. The locale appears automatically in the Language menu and toolbar selector.

Missing keys fall back to English, then Turkish, and finally the key itself. Keep locale key sets aligned; a locale comparison can be made by flattening each JSON object into dotted paths.

## Data Locations

- `characters/<character-folder>/rig.json`: reusable character definitions and artwork.
- `projects/<project-slug>/project.json` or `episode.json`: project or episode document.
- `projects/<project-slug>/characters/`: copied character library for portable workspaces.
- `projects/<project-slug>/audio_assets/`, `scene_assets/`, and `exports/`: workspace media and output folders.
- Per-user `.autosave.json`: recovery snapshot in the operating system's CutoutStudio application-data directory.

## Architecture

| Module | Responsibility |
| --- | --- |
| `main.py` | Application entry point, menus, project lifecycle, playback, and recovery |
| `models.py` | Character, scene, project, pose, and animation data models |
| `workshop_ui.py`, `workshop.py`, `library.py` | Rig workshop, pose/expression operations, and disk character library |
| `scene_editor.py`, `canvas.py`, `timeline.py` | Scene editor, graphics canvas, hierarchy, inspector, and timeline |
| `episode_models.py`, `episode_graph.py`, `episode_preview.py`, `episode_line_editor.py`, `episode_studio.py` | Episode data, graph, preview, dialogue editor, undo, and rendering orchestration |
| `audio_engine.py`, `audio_processing.py`, `audio_editor.py` | Recording, playback, audio processing, and pitch editing |
| `baker.py`, `baker_dialog.py` | Procedural animation and lip-sync keyframe baking |
| `exporter.py` | Background scene and media export |
| `image_utils.py`, `joint_splitter.py` | Image cleanup and limb splitting |
| `i18n.py`, `locales/` | Locale discovery and translated UI values |
| `paths.py`, `project_recovery.py`, `build.py` | Runtime resources, crash recovery, and standalone executable build |

## License

Cutout Studio is distributed under the MIT License. See [LICENSE](LICENSE).
