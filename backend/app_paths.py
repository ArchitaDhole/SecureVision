import os
import sys
from pathlib import Path

if getattr(sys, "frozen", False):
    # PyInstaller packaged application
    RESOURCE_DIR = Path(sys._MEIPASS)
    DATA_DIR = (
        Path(os.environ.get("LOCALAPPDATA", Path.home()))
        / "SECUREVISION"
    )
else:
    # Development application
    RESOURCE_DIR = Path(__file__).resolve().parent
    DATA_DIR = RESOURCE_DIR / "sface_data"

MODEL_DIR = RESOURCE_DIR / "models"

CAPTURE_DIR = DATA_DIR / "captures"
LOG_PATH = DATA_DIR / "events.jsonl"
SESSIONS_LOG_PATH = DATA_DIR / "sessions.json"
CAMERA_SETTINGS_FILE = DATA_DIR / "camera_settings.json"

EMBEDDINGS_FILE = DATA_DIR / "embeddings.npz"
LABELS_FILE = DATA_DIR / "labels.json"
USER_METADATA_FILE = DATA_DIR / "user_metadata.json"

DATA_DIR.mkdir(parents=True, exist_ok=True)
CAPTURE_DIR.mkdir(parents=True, exist_ok=True)