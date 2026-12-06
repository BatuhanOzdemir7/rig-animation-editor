# Contributing to Cutout Studio

Thanks for helping improve Cutout Studio. Keep changes focused, preserve existing project and character JSON formats, and describe user-visible behavior in English in the pull request.

## Development Setup

Use Python 3.10 or newer. Install the project dependencies with `python -m pip install -r requirements.txt`, then launch the application with `python main.py`.

## Architecture Map

- `main.py` owns the main window, project lifecycle, global settings, playback, and recovery.
- `models.py` defines persisted character, scene, keyframe, and project data.
- `workshop_ui.py`, `workshop.py`, and `library.py` handle character setup, pose and expression operations, and disk storage.
- `scene_editor.py`, `canvas.py`, and `timeline.py` implement scene editing and keyframe interaction.
- `episode_models.py`, `episode_graph.py`, `episode_preview.py`, `episode_line_editor.py`, and `episode_studio.py` implement episode data and UI.
- `audio_engine.py`, `audio_processing.py`, and `audio_editor.py` handle recording and sound processing.
- `baker.py` and `baker_dialog.py` generate editable animation keys; `exporter.py` renders scenes and episodes.
- `i18n.py` and `locales/` provide locale loading; `paths.py` and `build.py` support frozen builds.

## Localization

All new UI copy should use `tr("section.key")`; do not add UI labels directly to Python widgets. Add the same dotted key to `locales/en.json` and `locales/tr.json`, preserving placeholders such as `{path}`. Keep each `_meta` header's `code` and `name` values correct.

To add a locale, copy `locales/en.json`, name it with the locale code (for example `locales/de.json`), update `_meta` to `{"code": "de", "name": "Deutsch"}`, and translate all values while retaining the keys and format placeholders. Locale files are discovered at startup, so no Python changes are needed for a new language.

## Pull Requests

- Keep the change scoped and include a short explanation of the problem and solution.
- Preserve compatibility with `rig.json`, `cutout-studio-project`, and `cutout-studio-episode` files.
- Do not commit generated media, project workspaces, interpreter caches, or build artifacts.
- Use clear, atomic commit subjects with the Conventional Commits format.
