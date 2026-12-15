# Cartalyze (English summary)

Cartalyze 1.0.0-rc.4 (release candidate) is a desktop application (Python, PySide6, NumPy, OpenCV, Shapely, PyProj; optional QGIS/GDAL) for registering and comparing historical and modern maps: control-point and ORB/SIFT registration, change masks, regions of interest, object geometry, statistics, a lightweight 3D preview, reproducible research experiments and an optional AI assistant.

- The UI language is Russian; the full documentation is in Russian (see `README.md`, `docs/`).
- Two independent engines: Native (OpenCV) and QGIS/GDAL (optional, not bundled in the portable build).
- A change mask shows pixel differences, not confirmed changes of the terrain. Distances and areas are shown only for georeferenced maps.
- The core works without internet and without the AI assistant (experimental module; providers: Mistral, Groq, OpenRouter, Ollama, Custom OpenAI-compatible).
- Status: Linux verified; Windows scripts and CI prepared but **not verified**; see `ROADMAP.md`, `docs/rc4/REQUIREMENTS_MATRIX.md`.

Run from source: `pip install -r requirements.txt -r requirements-gui.txt && python run_cartalyze.py`. Tests: `QT_QPA_PLATFORM=offscreen python -m unittest discover -s tests -t .`.
License of the project: not defined (to be chosen by the repository owner). Third-party notices: `THIRD_PARTY_NOTICES.md`.
