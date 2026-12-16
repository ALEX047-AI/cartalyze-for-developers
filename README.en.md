# Cartalyze (English summary)

Cartalyze is a desktop GIS application (Python, PySide6, NumPy, OpenCV, Shapely, PyProj; optional QGIS/GDAL) for registering, comparing and analysing historical and modern maps across several epochs. The latest release is **2.0.0-rc.1** (release candidate); the `release/cartalyze-2.0.0` branch is working towards **2.0.0-rc.2** (see `CHANGELOG.md`, in Russian). The version string in the code is still `2.0.0-rc.1`.

What 2.0 provides:

- **Projects** (`.czproj`, format 3; formats 1 and 2 are migrated on open): layer groups, dates, epochs, GCPs, ROIs, notes, analysis history, saved transform, research results, forecasts, AI Center history. Undo/redo, `.bak` backups, autosave, crash recovery (offered at startup), portable `.czpkg` archives with SHA-256 checks.
- **Data**: PNG, JPEG, TIFF, GeoTIFF rasters; world files for PNG/JPEG; GeoJSON, Shapefile, GeoPackage, KML, CSV vectors (own codecs, no GDAL needed); raster reprojection; XYZ/WMS/WMTS network maps.
- **Registration**: manual GCPs with an affine or homography model and optional RANSAC outlier rejection; automatic ORB/SIFT + RANSAC; reuse of a saved transform; separate fit and holdout RMSE.
- **Comparison**: methods `baseline`, `refined`, `matched`, `adaptive`, `robust`; NoData and ROI limit the comparison area; automatic tiled mode when memory is short; a difference-magnitude map and a change-density heatmap. The heatmap shows density, not probability.
- **Objects and epochs**: colour-based heuristic detection of objects. There is **no neural network and no trained model**. The release also includes a labelling editor, multi-epoch tracking, an experimental forecast with an uncalibrated interval, and historical reconstruction with heuristic confidence.
- **Measurements and statistics**: distance, area and azimuth, geodesic on georeferenced maps and in pixels otherwise; ROI statistics, DBSCAN, k-means.
- **Batch processing, research experiments** (HTML report, reproducible manifests with `replay`), and an **optional AI Center**. AI Center supports Mistral, Groq, OpenRouter, Ollama, Custom, Anthropic and Gemini, plus Offline and Mock modes. The application works fully without AI.
- **CLI** `cartalyze-cli`: `selftest`, `demo`, `analyze`, `batch`, `replay`, `info`, `engines`, `manifest-create`, `research`, `reproject`.
- **Window (Concept D)**:
  - The header holds the workspaces Data, Registration, Comparison, Changes, Statistics, 3D and Research (Ctrl+1…7), plus a "More" menu with Objects, Epochs, AI Center and Batch.
  - The context-dependent "Compute" command runs on F5. History is Ctrl+H, Export is Ctrl+E, Assistant is Ctrl+J and Settings is Ctrl+,.
  - There is no menu bar: its former commands are under the "Menu" button.
  - The tool row has seven tools: select (V), pan (H), control points (G), distance (M), area (Shift+M), ROI (R) and note (N).
  - View modes are single, side by side, overlay, swipe, changes and blink (keys 1–6).
  - Layers, log and parameters panels toggle with F2/F3/F4.
  - Below the map is an epoch strip with A⇄B swap.
  - The start screen lists recent projects with search.

The UI and the full documentation are in Russian (`README.md`, `docs/`). A change mask shows pixel differences, not confirmed changes on the ground. All accuracy figures were obtained on **synthetic** data; real historical maps have not been evaluated. Live cloud AI providers and the QGIS/GDAL engine were not verified on the development machine. See `docs/KNOWN_LIMITATIONS.md`.

Run from source: `pip install -r requirements.txt -r requirements-gui.txt && python run_cartalyze.py`. Tests: `QT_QPA_PLATFORM=offscreen python -m unittest discover -s tests -t .`.
License of the project: not defined (to be chosen by the repository owner). Third-party notices: `THIRD_PARTY_NOTICES.md`.
