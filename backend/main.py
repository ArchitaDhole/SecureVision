from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse, FileResponse
from datetime import datetime
from pathlib import Path
from threading import Lock, Event, Thread
from queue import Queue
from email.message import EmailMessage
import smtplib
import os
import json
import cv2
import numpy as np
import time
import math
import uuid
import sys
from fastapi.staticfiles import StaticFiles
from dotenv import load_dotenv

try:
    import winsound
except ImportError:
    winsound = None

from register_face_sface import register_volunteer

app = FastAPI(
    title="SECUREVISION",
    description="CCTV Security Monitoring and Unverified Face Review System",
    version="3.0.0"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
    "http://localhost:5173",
    "http://localhost:5174",
    "http://127.0.0.1:8000",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

from app_paths import (
    RESOURCE_DIR,
    LOG_PATH,
    MODEL_DIR,
    DATA_DIR,
    CAPTURE_DIR,
    EMBEDDINGS_FILE,
    LABELS_FILE,
    USER_METADATA_FILE,
    SESSIONS_LOG_PATH,
)

if getattr(sys, "frozen", False):
    FRONTEND_DIST = RESOURCE_DIR / "frontend" / "dist"
else:
    FRONTEND_DIST = (
        Path(__file__).resolve().parent.parent
        / "frontend"
        / "dist"
    )

SIMILARITY_THRESHOLD = 0.50
ABSENCE_GRACE_SECONDS = 3.0
UNKNOWN_CONFIRMATION = 1.5
MIN_MATCH_DISTANCE = 60
CAMERA_RECONNECT_LIMIT = 3
CAMERA_RECONNECT_DELAY = 1.0
CAMERA_SCAN_LIMIT = 10
SESSION_PERSIST_INTERVAL = 1.0
CAMERA_SETTINGS_PATH = DATA_DIR / "camera_settings.json"
EMAIL_ENV_PATH = DATA_DIR / "email.env"
EMAIL_SETTINGS_PATH = DATA_DIR / "email_settings.json"
EMAIL_QUEUE = Queue()
email_settings_lock = Lock()
email_worker_thread = None

# SMTP credentials are loaded from a private local file outside the source tree.
load_dotenv(EMAIL_ENV_PATH, override=False)


def load_selected_camera():
    if CAMERA_SETTINGS_PATH.exists():
        try:
            with open(CAMERA_SETTINGS_PATH, "r", encoding="utf-8") as file:
                settings = json.load(file)
            index = int(settings.get("camera_index", 0))
            return max(0, min(index, CAMERA_SCAN_LIMIT - 1))
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            pass
    return 0


def save_selected_camera(index):
    global selected_camera_index
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    temp_path = CAMERA_SETTINGS_PATH.with_suffix(".tmp")
    with open(temp_path, "w", encoding="utf-8") as file:
        json.dump({"camera_index": index}, file, indent=4)
    temp_path.replace(CAMERA_SETTINGS_PATH)
    selected_camera_index = index


selected_camera_index = load_selected_camera()

camera_lock = Lock()
events_lock = Lock()
sessions_lock = Lock()
deleted_session_ids_lock = Lock()
deleted_session_ids = set()
capture_lock = Lock()
camera_stop_event = Event()
capture_enabled = False

PROCESS_STARTED_AT = time.time()
last_camera_frame_at = None
camera_frame_count = 0
camera_last_error = None
camera_started_at = None

def read_user_metadata():
    if not USER_METADATA_FILE.exists():
        return {}
    try:
        with open(USER_METADATA_FILE, "r", encoding="utf-8") as file:
            data = json.load(file)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}

def write_user_metadata(metadata):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    temp_path = USER_METADATA_FILE.with_suffix(".tmp")
    with open(temp_path, "w", encoding="utf-8") as file:
        json.dump(metadata, file, indent=4)
    temp_path.replace(USER_METADATA_FILE)

detector = cv2.FaceDetectorYN_create(
    str(MODEL_DIR / "face_detection_yunet_2023mar.onnx"),
    "",
    (640, 480),
    0.7,
    0.3,
    5000
)
recognizer = cv2.FaceRecognizerSF_create(
    str(MODEL_DIR / "face_recognition_sface_2021dec.onnx"),
    ""
)

registered_embeddings = np.empty((0, 128), dtype=np.float32)
labels = []


def reload_registered_data():
    global registered_embeddings, labels

    if EMBEDDINGS_FILE.exists() and LABELS_FILE.exists():
        data = np.load(EMBEDDINGS_FILE)
        try:
            new_embeddings = data["embeddings"].astype(np.float32)
        finally:
            data.close()

        with open(LABELS_FILE, "r", encoding="utf-8") as file:
            new_labels = json.load(file)

        if len(new_embeddings) != len(new_labels):
            raise ValueError("Embeddings and labels do not match.")

        registered_embeddings = new_embeddings
        labels = new_labels
    else:
        registered_embeddings = np.empty((0, 128), dtype=np.float32)
        labels = []


reload_registered_data()


# -------------------- EVENT STORAGE --------------------

def read_events():
    if not LOG_PATH.exists():
        return []

    events = []
    changed = False

    with open(LOG_PATH, "r", encoding="utf-8") as file:
        for line_number, line in enumerate(file, start=1):
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                print(f"Skipping malformed event-log line {line_number}.")
                continue

            if "id" not in event:
                event["id"] = str(uuid.uuid4())
                changed = True
            if "reviewed" not in event:
                event["reviewed"] = False
                changed = True
            events.append(event)

    if changed:
        write_events(events)

    return events


def write_events(events):
    temp_path = LOG_PATH.with_suffix(".tmp")
    with open(temp_path, "w", encoding="utf-8") as file:
        for event in events:
            file.write(json.dumps(event) + "\n")
    temp_path.replace(LOG_PATH)


def append_event(event):
    event["id"] = str(uuid.uuid4())
    event["reviewed"] = False
    with events_lock:
        events = read_events()
        events.append(event)
        write_events(events)
    return event


# -------------------- EMAIL NOTIFICATION SERVICE --------------------

def get_smtp_config():
    username = os.getenv("SECUREVISION_SMTP_USERNAME", "").strip()
    password = os.getenv("SECUREVISION_SMTP_PASSWORD", "").strip()
    host = os.getenv("SECUREVISION_SMTP_HOST", "smtp.gmail.com").strip()
    port_text = os.getenv("SECUREVISION_SMTP_PORT", "465").strip()
    sender = os.getenv("SECUREVISION_SMTP_FROM", username).strip()

    try:
        port = int(port_text)
    except ValueError:
        port = 465

    return {
        "host": host,
        "port": port,
        "username": username,
        "password": password,
        "sender": sender,
        "configured": bool(host and username and password and sender and 1 <= port <= 65535)
    }


def read_email_settings():
    defaults = {
        "enabled": False,
        "recipient": "",
    }

    if not EMAIL_SETTINGS_PATH.exists():
        return defaults

    try:
        with open(EMAIL_SETTINGS_PATH, "r", encoding="utf-8") as file:
            stored = json.load(file)
        if not isinstance(stored, dict):
            return defaults
        defaults.update({
            "enabled": stored.get("enabled", False) is True,
            "recipient": str(stored.get("recipient", "")).strip()
        })
        return defaults
    except (OSError, json.JSONDecodeError):
        return defaults


def write_email_settings(settings):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    temporary_path = EMAIL_SETTINGS_PATH.with_suffix(".tmp")
    with open(temporary_path, "w", encoding="utf-8") as file:
        json.dump(settings, file, indent=4)
    temporary_path.replace(EMAIL_SETTINGS_PATH)


def email_configuration_status():
    smtp = get_smtp_config()
    settings = read_email_settings()
    return {
        "enabled": settings["enabled"],
        "recipient": settings["recipient"],
        "smtp_configured": smtp["configured"],
        "smtp_host": smtp["host"] if smtp["configured"] else None,
        "smtp_port": smtp["port"] if smtp["configured"] else None,
        "sender": smtp["sender"] if smtp["configured"] else None,
        "ready": bool(
            settings["enabled"]
            and settings["recipient"]
            and smtp["configured"]
        )
    }


def send_email_message(subject, body, recipient, attachment_filename=None):
    smtp = get_smtp_config()
    if not smtp["configured"]:
        raise RuntimeError(
            "SMTP is not configured. Add the sender credentials to email.env."
        )

    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = smtp["sender"]
    message["To"] = recipient
    message.set_content(body)

    # Attach only a consent-enabled review screenshot stored inside CAPTURE_DIR.
    # A missing/deleted screenshot does not prevent the email from being sent.
    if attachment_filename:
        safe_name = Path(str(attachment_filename)).name
        if safe_name == str(attachment_filename) and safe_name.lower().endswith(".jpg"):
            attachment_path = CAPTURE_DIR / safe_name
            try:
                if attachment_path.is_file() and attachment_path.resolve().parent == CAPTURE_DIR.resolve():
                    with open(attachment_path, "rb") as image_file:
                        message.add_attachment(
                            image_file.read(),
                            maintype="image",
                            subtype="jpeg",
                            filename=safe_name
                        )
            except OSError as error:
                print("Could not attach review screenshot:", error)

    if smtp["port"] == 465:
        with smtplib.SMTP_SSL(
            smtp["host"], smtp["port"], timeout=20
        ) as server:
            server.login(smtp["username"], smtp["password"])
            server.send_message(message)
    else:
        with smtplib.SMTP(
            smtp["host"], smtp["port"], timeout=20
        ) as server:
            server.ehlo()
            server.starttls()
            server.ehlo()
            server.login(smtp["username"], smtp["password"])
            server.send_message(message)


def build_session_email(session, notification_type):
    duration = max(0.0, float(session.get("observed_duration_seconds", 0.0)))
    minutes, seconds = divmod(int(duration), 60)
    duration_text = f"{minutes} min {seconds} sec"

    subject_label = "Unverified face detected"

    body = (
        "SECUREVISION - CCTV Security Monitoring\n\n"
        f"{subject_label}\n"
        f"Session ID: {session.get('session_id', 'Unavailable')}\n"
        f"First detected: {session.get('first_detected_at', 'Unavailable')}\n"
        f"Last observed: {session.get('last_seen_at', 'Unavailable')}\n"
        f"Observed duration so far: {duration_text}\n"
        f"Session status: {session.get('status', 'Unknown')}\n\n"
        "Please review the event in the SECUREVISION dashboard. "
        "An unmatched face is not proof of identity or wrongdoing; "
        "camera angle, lighting, or an unregistered volunteer may affect "
        "the result. Human review is required.\n"
    )
    return f"SECUREVISION: {subject_label}", body


def save_notification_result(session_id, session_reference, notification_type, success, error=None):
    now = datetime.now()
    with sessions_lock:
        sessions = read_sessions()
        stored_session = next(
            (
                item for item in sessions
                if item.get("session_id") == session_id
            ),
            None
        )

        if stored_session is None:
            return

        history = stored_session.setdefault("notification_history", [])
        history.append({
            "type": notification_type,
            "timestamp": now.isoformat(),
            "status": "Sent" if success else "Failed",
            "details": None if success else str(error)[:240]
        })
        stored_session["notification_attempt_count"] = (
            int(stored_session.get("notification_attempt_count", 0)) + 1
        )

        if success:
            stored_session["notification_count"] = (
                int(stored_session.get("notification_count", 0)) + 1
            )
            stored_session["notification_status"] = "Sent"
            stored_session["last_notification_at"] = now.isoformat()
        else:
            stored_session["notification_status"] = "Failed"
        stored_session["notification_pending"] = False

        temporary_path = SESSIONS_LOG_PATH.with_suffix(".tmp")
        with open(temporary_path, "w", encoding="utf-8") as file:
            json.dump(sessions, file, indent=4)
        temporary_path.replace(SESSIONS_LOG_PATH)

        if session_reference is not None:
            session_reference.update({
                key: stored_session.get(key)
                for key in (
                    "notification_count",
                    "notification_attempt_count",
                    "notification_status",
                    "notification_history",
                    "last_notification_at",
                    "notification_pending"
                )
            })


def email_worker():
    while True:
        job = EMAIL_QUEUE.get()
        email_sent = False
        try:
            subject, body = build_session_email(
                job["session"], job["notification_type"]
            )
            send_email_message(
                subject,
                body,
                job["recipient"],
                job["session"].get("capture_filename")
            )
            email_sent = True
            print(
                f"Email notification sent for session {job['session_id']}."
            )
        except Exception as error:
            print("Email notification failed:", error)
        finally:
            # A history-file failure must never terminate this worker thread.
            try:
                save_notification_result(
                    job["session_id"],
                    job.get("session_reference"),
                    job["notification_type"],
                    email_sent,
                    None if email_sent else "Email delivery failed; check backend log."
                )
            except Exception as history_error:
                print("Could not save email notification history:", history_error)
                reference = job.get("session_reference")
                if reference is not None:
                    reference["notification_pending"] = False
                    reference["notification_status"] = (
                        "Sent; history save failed" if email_sent
                        else "Failed; history save failed"
                    )
            finally:
                EMAIL_QUEUE.task_done()


def queue_session_notification(session, notification_type):
    """Queue email work without allowing a persistence error to break video."""
    settings = read_email_settings()
    smtp = get_smtp_config()

    if not settings["enabled"]:
        session["notification_status"] = "Disabled"
        return False

    if not settings["recipient"] or not smtp["configured"]:
        session["notification_status"] = "Not configured"
        return False

    if session.get("notification_pending"):
        return False

    previous_state = {
        key: session.get(key)
        for key in (
            "notification_pending",
            "notification_status",
        )
    }

    try:
        session["notification_pending"] = True
        session["notification_status"] = "Queued"

        # Persist before queueing, but isolate any disk error from camera code.
        save_session(session, preserve_notification_state=False)
        EMAIL_QUEUE.put({
            "session_id": session["session_id"],
            "session": session.copy(),
            "session_reference": session,
            "notification_type": notification_type,
            "recipient": settings["recipient"]
        })
        return True
    except Exception as error:
        for key, value in previous_state.items():
            if value is None:
                session.pop(key, None)
            else:
                session[key] = value
        session["notification_pending"] = False
        session["notification_status"] = "Queue failed"
        print("Could not queue email notification:", error)
        return False



def start_email_worker():
    global email_worker_thread
    if email_worker_thread is None or not email_worker_thread.is_alive():
        email_worker_thread = Thread(
            target=email_worker,
            name="SECUREVISION-EmailWorker",
            daemon=True
        )
        email_worker_thread.start()


@app.on_event("startup")
def initialize_email_worker():
    start_email_worker()


# -------------------- UNVERIFIED-PERSON SESSIONS --------------------

def read_sessions():
    if not SESSIONS_LOG_PATH.exists():
        return []
    try:
        with open(SESSIONS_LOG_PATH, "r", encoding="utf-8") as file:
            data = json.load(file)
        return data if isinstance(data, list) else []
    except (OSError, json.JSONDecodeError):
        return []

def write_sessions(sessions):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    temp_path = SESSIONS_LOG_PATH.with_suffix(".tmp")
    with open(temp_path, "w", encoding="utf-8") as file:
        json.dump(sessions, file, indent=4)
    temp_path.replace(SESSIONS_LOG_PATH)

def save_session(session, preserve_notification_state=True):
    with sessions_lock:
        # A session deleted from the dashboard must not be recreated by the
        # still-running camera tracker when it next updates its duration.
        with deleted_session_ids_lock:
            if session.get("session_id") in deleted_session_ids:
                return
        sessions = read_sessions()
        protected_fields = (
            "notification_count",
            "notification_attempt_count",
            "notification_status",
            "notification_history",
            "last_notification_at",
            "notification_pending"
        )
        for index, existing in enumerate(sessions):
            if existing.get("session_id") == session["session_id"]:
                updated = session.copy()
                if preserve_notification_state:
                    for field in protected_fields:
                        if field in existing:
                            updated[field] = existing[field]
                sessions[index] = updated
                session.update({
                    field: updated[field]
                    for field in protected_fields
                    if field in updated
                })
                break
        else:
            sessions.append(session.copy())
        write_sessions(sessions)

def start_tracking_session(track, score, frame, bbox):
    now = datetime.now()
    session = {
        "session_id": str(uuid.uuid4()),
        "first_detected_at": datetime.fromtimestamp(track["unknown_since"]).isoformat(),
        "last_seen_at": now.isoformat(),
        "departed_at": None,
        "observed_duration_seconds": 0.0,
        "status": "Active",
        "notification_count": 0,
        "notification_attempt_count": 0,
        "notification_status": "Not configured",
        "notification_history": [],
        "notification_pending": False,
    }
    track["session"] = session
    track["last_session_save_at"] = time.time()

    # Keep disk writes out of the high-frequency camera-frame path where possible.
    save_session(session)
    event = log_review_event(score, frame, bbox, session["session_id"])
    track["event_id"] = event["id"]
    session["capture_filename"] = event.get("capture_filename")
    queue_session_notification(session, "Initial alert")
    save_session(session, preserve_notification_state=False)
    return session


def update_tracking_session(track, now):
    """Update observed duration only; duration tracking only."""
    session = track.get("session")
    if not session or session.get("status") != "Active":
        return

    session["last_seen_at"] = datetime.fromtimestamp(now).isoformat()
    session["observed_duration_seconds"] = round(
        max(0.0, now - track["unknown_since"]), 1
    )

    # Do not perform SMTP-related work on the camera
    # thread. Persist duration at a limited rate, with errors isolated.
    last_saved_at = track.get("last_session_save_at", 0.0)
    if now - last_saved_at >= SESSION_PERSIST_INTERVAL:
        try:
            save_session(session)
            track["last_session_save_at"] = now
        except Exception as error:
            print("Could not update session history:", error)


def end_tracking_session(track, ended_at=None):
    session = track.get("session")
    if not session or session.get("status") != "Active":
        return
    ended_at = time.time() if ended_at is None else ended_at
    session["departed_at"] = datetime.fromtimestamp(ended_at).isoformat()
    session["last_seen_at"] = datetime.fromtimestamp(track["last_seen"]).isoformat()
    session["observed_duration_seconds"] = round(
        max(0.0, track["last_seen"] - track["unknown_since"]), 1
    )
    session["status"] = "Ended"
    save_session(session)

# -------------------- SCREENSHOTS --------------------

def save_review_capture(frame, bbox):
    with capture_lock:
        enabled = capture_enabled

    if not enabled or frame is None:
        return None

    filename = f"review_{uuid.uuid4().hex}.jpg"
    filepath = CAPTURE_DIR / filename

    try:
        image = frame.copy()
        x, y, w, h = [int(value) for value in bbox]
        cv2.rectangle(image, (x, y), (x + w, y + h), (0, 0, 255), 2)
        cv2.putText(
            image, "Review Required", (x, max(y - 10, 25)),
            cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 255), 2
        )
        if cv2.imwrite(
            str(filepath), image, [cv2.IMWRITE_JPEG_QUALITY, 85]
        ):
            return filename
    except Exception as error:
        print("Screenshot capture failed:", error)

    if filepath.exists():
        filepath.unlink()
    return None


def delete_capture(filename):
    if not filename or Path(filename).name != filename:
        return
    filepath = CAPTURE_DIR / filename
    if filepath.exists() and filepath.is_file():
        filepath.unlink()


# -------------------- BASIC ENDPOINTS --------------------

@app.get("/")
def home():
    index_file = FRONTEND_DIST / "index.html"

    if index_file.is_file():
        return FileResponse(index_file)

    return {
        "message": "SECUREVISION API is running.",
        "status": "active"
    }

@app.get("/health")
def health_check():
    return {"status": "healthy", "timestamp": datetime.now().isoformat()}


@app.get("/system-info")
def system_info():
    with capture_lock:
        screenshot_status = capture_enabled

    return {
        "project": "SECUREVISION",
        "backend": "FastAPI",
        "camera_status": "In use" if camera_lock.locked() else "Available",
        "monitoring_status": (
            "Stopping" if camera_stop_event.is_set()
            else "Active" if camera_lock.locked()
            else "Stopped"
        ),
        "screenshot_capture_enabled": screenshot_status,
        "camera_reconnect_limit": CAMERA_RECONNECT_LIMIT
    }


@app.get("/system-health")
def get_system_health():
    camera_active = camera_lock.locked()
    detection_models = {
        "YuNet face detector": (MODEL_DIR / "face_detection_yunet_2023mar.onnx").is_file(),
        "SFace recognizer": (MODEL_DIR / "face_recognition_sface_2021dec.onnx").is_file()
    }
    with capture_lock:
        screenshot_status = capture_enabled

    return {
        "backend_status": "Online",
        "camera_status": "Active" if camera_active and not camera_stop_event.is_set()
            else "Stopping" if camera_stop_event.is_set()
            else "Stopped",
        "camera_active": camera_active and not camera_stop_event.is_set(),
        "last_camera_frame_at": (
            datetime.fromtimestamp(last_camera_frame_at).isoformat()
            if last_camera_frame_at else None
        ),
        "camera_frame_count": camera_frame_count,
        "camera_last_error": camera_last_error,
        "camera_started_at": (
            datetime.fromtimestamp(camera_started_at).isoformat()
            if camera_started_at else None
        ),
        "detection_models": detection_models,
        "models_ready": all(detection_models.values()),
        "registered_people": len(set(labels)),
        "registered_samples": len(labels),
        "event_log_available": LOG_PATH.exists(),
        "capture_directory_available": CAPTURE_DIR.exists(),
        "screenshot_capture_enabled": screenshot_status,
        "uptime_seconds": max(0, int(time.time() - PROCESS_STARTED_AT)),
        "checked_at": datetime.now().isoformat()
    }


@app.get("/capture-mode")
def get_capture_mode():
    with capture_lock:
        return {"enabled": capture_enabled}


@app.post("/capture-mode")
def set_capture_mode(data: dict):
    global capture_enabled

    enabled = data.get("enabled", False)
    consent = data.get("consent", False)

    if not isinstance(enabled, bool):
        raise HTTPException(400, "Capture mode must be true or false.")
    if enabled and consent is not True:
        raise HTTPException(400, "Consent confirmation is required.")

    with capture_lock:
        capture_enabled = enabled

    return {
        "success": True,
        "enabled": enabled,
        "message": (
            "Screenshot capture enabled for the consented demo area."
            if enabled else "Screenshot capture disabled."
        )
    }


@app.get("/captures/{filename}")
def get_capture(filename: str):
    if Path(filename).name != filename or not filename.lower().endswith(".jpg"):
        raise HTTPException(400, "Invalid screenshot filename.")

    filepath = CAPTURE_DIR / filename
    if not filepath.exists() or not filepath.is_file():
        raise HTTPException(404, "Screenshot not found.")

    return FileResponse(filepath, media_type="image/jpeg", filename=filename)


@app.get("/sessions")
def get_sessions():
    with sessions_lock:
        sessions = read_sessions()
    sessions.sort(key=lambda item: item.get("first_detected_at", ""), reverse=True)
    return {"total_sessions": len(sessions), "sessions": sessions}


@app.delete("/sessions/{session_id}")
def delete_session(session_id: str):
    """Delete one session record without allowing the live tracker to recreate it."""
    with sessions_lock:
        sessions = read_sessions()
        remaining = [
            session for session in sessions
            if session.get("session_id") != session_id
        ]
        if len(remaining) == len(sessions):
            raise HTTPException(status_code=404, detail="Session not found.")

        with deleted_session_ids_lock:
            deleted_session_ids.add(session_id)
        write_sessions(remaining)

    return {"success": True, "message": "Session record deleted."}


@app.delete("/sessions")
def delete_all_sessions():
    """Clear all session records, including active records, safely."""
    with sessions_lock:
        sessions = read_sessions()
        deleted_ids = [
            str(session.get("session_id"))
            for session in sessions
            if session.get("session_id")
        ]
        with deleted_session_ids_lock:
            deleted_session_ids.update(deleted_ids)
        write_sessions([])

    return {
        "success": True,
        "deleted_sessions": len(sessions),
        "message": "All session history records deleted. Existing tracking sessions will not recreate these records."
    }


@app.delete("/email/history")
def clear_email_history():
    """Clear notification history/counters while retaining all session records."""
    cleared_sessions = 0
    with sessions_lock:
        sessions = read_sessions()
        for session in sessions:
            if session.get("notification_history") or session.get("notification_attempt_count", 0) or session.get("notification_count", 0):
                cleared_sessions += 1
            session["notification_history"] = []
            session["notification_count"] = 0
            session["notification_attempt_count"] = 0
            session["last_notification_at"] = None
            if not session.get("notification_pending"):
                session["notification_status"] = "No history"
        write_sessions(sessions)

    return {
        "success": True,
        "cleared_sessions": cleared_sessions,
        "message": "Stored email history cleared. Session records were retained."
    }


@app.get("/email/settings")
def get_email_settings():
    return email_configuration_status()


@app.put("/email/settings")
def update_email_settings(data: dict):
    recipient = str(data.get("recipient", "")).strip()
    enabled = data.get("enabled", False)
    settings = {
        "enabled": enabled,
        "recipient": recipient
    }
    with email_settings_lock:
        write_email_settings(settings)

    return {
        "success": True,
        "message": "Email notification settings saved.",
        **email_configuration_status()
    }


@app.post("/email/test")
def send_test_email():
    settings = read_email_settings()
    if not settings["recipient"]:
        raise HTTPException(400, "Set a recipient email address first.")
    if not get_smtp_config()["configured"]:
        raise HTTPException(
            400,
            "SMTP is not configured. Add the sender credentials to email.env."
        )

    try:
        send_email_message(
            "SECUREVISION test email",
            (
                "This is a test email from SECUREVISION.\n\n"
                "If you received this message, SMTP email delivery is working."
            ),
            settings["recipient"]
        )
    except Exception as error:
        raise HTTPException(502, f"Test email failed: {str(error)[:240]}")

    return {
        "success": True,
        "message": f"Test email sent to {settings['recipient']}."
    }


# -------------------- CAMERA CONTROL --------------------

@app.get("/cameras")
def get_available_cameras():
    if not camera_lock.acquire(blocking=False):
        raise HTTPException(
            409,
            "The camera is busy. Stop monitoring or registration before refreshing."
        )

    cameras = []
    try:
        for index in range(CAMERA_SCAN_LIMIT):
            camera = create_camera_capture(index)
            if camera is None:
                continue
            try:
                success, frame = camera.read()
                if success and frame is not None:
                    cameras.append({
                        "index": index,
                        "name": f"Camera {index}",
                        "available": True,
                        "width": int(camera.get(cv2.CAP_PROP_FRAME_WIDTH)),
                        "height": int(camera.get(cv2.CAP_PROP_FRAME_HEIGHT))
                    })
            finally:
                camera.release()
    finally:
        camera_lock.release()

    return {
        "total_cameras": len(cameras),
        "selected_camera": selected_camera_index,
        "cameras": cameras
    }


@app.post("/camera/select")
def select_camera(data: dict):
    index = data.get("camera_index")
    if isinstance(index, bool) or not isinstance(index, int):
        raise HTTPException(400, "Camera index must be an integer.")
    if index < 0 or index >= CAMERA_SCAN_LIMIT:
        raise HTTPException(
            400,
            f"Camera index must be between 0 and {CAMERA_SCAN_LIMIT - 1}."
        )

    if not camera_lock.acquire(blocking=False):
        raise HTTPException(
            409,
            "Stop monitoring or registration before switching cameras."
        )

    camera = None
    try:
        camera = create_camera_capture(index)
        if camera is None or not camera.isOpened():
            raise HTTPException(
                400,
                f"Camera {index} could not be opened. Check its connection."
            )

        success, frame = camera.read()
        if not success or frame is None:
            raise HTTPException(
                400,
                f"Camera {index} opened but did not provide a video frame."
            )

        save_selected_camera(index)
        return {
            "success": True,
            "selected_camera": index,
            "message": f"Camera {index} selected successfully."
        }
    finally:
        if camera is not None:
            camera.release()
        camera_lock.release()


@app.get("/camera/status")
def get_camera_status():
    return {
        "camera_in_use": camera_lock.locked(),
        "stop_requested": camera_stop_event.is_set(),
        "selected_camera": selected_camera_index,
        "status": (
            "Stopping" if camera_stop_event.is_set()
            else "Active" if camera_lock.locked()
            else "Stopped"
        )
    }


@app.post("/camera/stop")
def stop_camera():
    global capture_enabled

    with capture_lock:
        capture_enabled = False

    camera_stop_event.set()
    acquired = camera_lock.acquire(timeout=8)

    if not acquired:
        raise HTTPException(
            409,
            "Camera is still stopping. Please wait a few seconds and try again."
        )

    try:
        return {
            "success": True,
            "message": "Camera stopped and released. Screenshot capture disabled.",
            "camera_status": "Stopped"
        }
    finally:
        camera_lock.release()


# -------------------- PARTICIPANT MANAGEMENT --------------------

@app.get("/registered-users")
def get_registered_users():
    users = {}
    for name in labels:
        users[name] = users.get(name, 0) + 1

    metadata = read_user_metadata()
    return {
        "total_users": len(users),
        "total_samples": len(labels),
        "users": [
            {
                "name": name,
                "samples": count,
                "registered_at": metadata.get(name, {}).get("registered_at")
            }
            for name, count in users.items()
        ]
    }


@app.post("/register-user")
def register_user(data: dict):
    name = str(data.get("name", "")).strip()
    consent = data.get("consent", False)

    if not name:
        raise HTTPException(400, "Name cannot be empty.")
    if consent is not True:
        raise HTTPException(400, "Explicit consent is required.")
    if name.lower() in [label.lower() for label in labels]:
        raise HTTPException(409, "This name is already registered.")

    camera_stop_event.set()
    acquired = camera_lock.acquire(timeout=8)
    if not acquired:
        raise HTTPException(409, "Camera is still in use. Stop live monitoring and try again.")

    try:
        if name.lower() in [label.lower() for label in labels]:
            raise HTTPException(409, "This name is already registered.")

        result = register_volunteer(name=name, consent=consent)
        if result.get("success"):
            reload_registered_data()
            metadata = read_user_metadata()
            metadata[name] = {"registered_at": datetime.now().isoformat()}
            write_user_metadata(metadata)
        return result
    except HTTPException:
        raise
    except Exception as error:
        raise HTTPException(500, str(error))
    finally:
        camera_lock.release()


@app.delete("/registered-users/{name}")
def delete_registered_user(name: str):
    global registered_embeddings, labels

    name = name.strip()
    if not name:
        raise HTTPException(400, "Name cannot be empty.")

    camera_stop_event.set()
    acquired = camera_lock.acquire(timeout=8)
    if not acquired:
        raise HTTPException(409, "Camera is still in use. Try again.")

    try:
        matching = [i for i, label in enumerate(labels) if label.lower() == name.lower()]
        if not matching:
            raise HTTPException(404, "Registered user not found.")

        keep = [i for i, label in enumerate(labels) if label.lower() != name.lower()]
        updated_embeddings = registered_embeddings[keep]
        updated_labels = [labels[i] for i in keep]

        # Do not retain backup copies of biometric embeddings after deletion.
        temp_embeddings = DATA_DIR / "embeddings.delete.tmp.npz"
        temp_labels = DATA_DIR / "labels.delete.tmp.json"

        try:
            np.savez_compressed(temp_embeddings, embeddings=updated_embeddings)
            with open(temp_labels, "w", encoding="utf-8") as file:
                json.dump(updated_labels, file, indent=4)
            temp_embeddings.replace(EMBEDDINGS_FILE)
            temp_labels.replace(LABELS_FILE)

            # Remove legacy backup files that could otherwise retain deleted
            # participant embeddings or labels from an earlier app version.
            for backup_path in (
                EMBEDDINGS_FILE.with_suffix(".backup.npz"),
                LABELS_FILE.with_suffix(".backup.json")
            ):
                if backup_path.exists():
                    backup_path.unlink()
        finally:
            if temp_embeddings.exists():
                temp_embeddings.unlink()
            if temp_labels.exists():
                temp_labels.unlink()

        metadata = read_user_metadata()
        for stored_name in list(metadata):
            if stored_name.lower() == name.lower():
                metadata.pop(stored_name, None)
        write_user_metadata(metadata)

        reload_registered_data()
        return {
            "success": True,
            "message": f"Registration for {name} deleted.",
            "remaining_users": len(set(labels))
        }
    finally:
        camera_lock.release()


# -------------------- EVENT ENDPOINTS --------------------

@app.post("/events")
def receive_event(event: dict):
    required = ["event", "status", "timestamp"]
    if not all(field in event for field in required):
        raise HTTPException(400, "Missing required event information.")
    if "similarity" not in event and "confidence" not in event:
        raise HTTPException(400, "A similarity score is required.")
    append_event(event)
    return {"success": True, "message": "Event saved successfully."}


@app.get("/events")
def get_events():
    with events_lock:
        events = read_events()
    return {"total_events": len(events), "events": events}


@app.post("/events/{event_id}/review")
def mark_event_reviewed(event_id: str):
    with events_lock:
        events = read_events()
        for event in events:
            if event.get("id") == event_id:
                event["reviewed"] = True
                event["reviewed_at"] = datetime.now().isoformat()
                write_events(events)
                return {"success": True, "message": "Event marked as reviewed."}
    raise HTTPException(404, "Event not found.")


@app.delete("/events/{event_id}")
def delete_event(event_id: str):
    with events_lock:
        events = read_events()
        match = next((item for item in events if item.get("id") == event_id), None)
        if match is None:
            raise HTTPException(404, "Event not found.")
        write_events([item for item in events if item.get("id") != event_id])

    delete_capture(match.get("capture_filename"))
    return {"success": True, "message": "Event and associated screenshot deleted."}


@app.delete("/events")
def delete_all_events():
    with events_lock:
        events = read_events()
        LOG_PATH.write_text("", encoding="utf-8")

    for event in events:
        delete_capture(event.get("capture_filename"))

    return {"success": True, "message": "All events and associated screenshots deleted."}


# -------------------- FACE RECOGNITION --------------------

def get_center(bbox):
    x, y, w, h = bbox
    return x + w / 2, y + h / 2


def get_match_distance(bbox1, bbox2):
    center1 = get_center(bbox1)
    center2 = get_center(bbox2)
    return math.hypot(center1[0] - center2[0], center1[1] - center2[1])


def recognize_face(face, resized):
    aligned = recognizer.alignCrop(resized, face)
    embedding = recognizer.feature(aligned)

    if len(registered_embeddings) == 0:
        return None, 0.0

    scores = [
        float(recognizer.match(
            embedding,
            registered.reshape(1, -1),
            cv2.FaceRecognizerSF_FR_COSINE
        ))
        for registered in registered_embeddings
    ]

    best_index = int(np.argmax(scores))
    best_score = scores[best_index]

    if best_score >= SIMILARITY_THRESHOLD:
        return labels[best_index], best_score
    return None, best_score


# -------------------- REVIEW EVENT + DEDUPLICATION --------------------

def log_review_event(score, frame, bbox, session_id=None):
    capture_filename = save_review_capture(frame, bbox)
    rounded_score = round(float(score), 3)

    event = {
        "event": "Face requires review",
        "status": "Review Required",
        "similarity": rounded_score,
        "score_type": "SFace cosine similarity",
        "timestamp": datetime.now().isoformat(),
        "capture_filename": capture_filename,
        "session_id": session_id
    }

    append_event(event)
    print("Review event saved.")
    return event


# -------------------- CAMERA STREAM --------------------

def create_camera_capture(camera_index):
    # Try common Windows camera backends, then OpenCV's default backend.
    for backend in (cv2.CAP_DSHOW, cv2.CAP_MSMF, cv2.CAP_ANY):
        camera = cv2.VideoCapture(camera_index, backend)
        if camera.isOpened():
            return camera
        camera.release()
    return None


def open_camera_with_retries(camera_index=None):
    if camera_index is None:
        camera_index = selected_camera_index

    for attempt in range(1, CAMERA_RECONNECT_LIMIT + 1):
        if camera_stop_event.is_set():
            return None

        camera = create_camera_capture(camera_index)
        if camera is not None and camera.isOpened():
            print(f"Camera {camera_index} connected (attempt {attempt}).")
            return camera

        if camera is not None:
            camera.release()

        print(
            f"Camera {camera_index} open attempt "
            f"{attempt}/{CAMERA_RECONNECT_LIMIT} failed."
        )
        if attempt < CAMERA_RECONNECT_LIMIT:
            time.sleep(CAMERA_RECONNECT_DELAY)

    return None


def generate_frames():
    global last_camera_frame_at, camera_frame_count, camera_last_error, camera_started_at
    camera = None

    if not camera_lock.acquire(blocking=False):
        print("Camera is already in use.")
        return

    try:
        camera_stop_event.clear()
        camera = open_camera_with_retries()

        if camera is None:
            camera_last_error = "Camera could not be opened after retry attempts."
            print(camera_last_error)
            return

        camera_started_at = time.time()
        camera_last_error = None
        tracks = {}
        next_track_id = 1
        consecutive_read_failures = 0

        print("Camera monitoring started.")

        while not camera_stop_event.is_set():
            success, frame = camera.read()

            if not success or frame is None:
                consecutive_read_failures += 1
                print(
                    f"Camera read failed "
                    f"({consecutive_read_failures}/{CAMERA_RECONNECT_LIMIT})."
                )
                camera.release()
                camera = None

                camera_last_error = (
                    f"Camera read failed {consecutive_read_failures} consecutive times."
                )
                if consecutive_read_failures >= CAMERA_RECONNECT_LIMIT:
                    print("Camera reconnect limit reached; ending this stream.")
                    break

                time.sleep(CAMERA_RECONNECT_DELAY)
                camera = open_camera_with_retries()
                if camera is None:
                    camera_last_error = "Camera reconnection failed."
                    break
                camera_last_error = None
                camera_started_at = time.time()
                continue

            consecutive_read_failures = 0
            last_camera_frame_at = time.time()
            camera_frame_count += 1
            resized = cv2.resize(frame, (640, 480))
            current_time = time.time()

            detections = []
            try:
                detector.setInputSize((640, 480))
                _, faces = detector.detect(resized)

                if faces is not None:
                    for face in faces:
                        bbox = face[:4].astype(int)
                        identity, score = recognize_face(face, resized)
                        detections.append({
                            "bbox": bbox,
                            "identity": identity,
                            "score": score,
                            "track_id": None
                        })
            except Exception as error:
                # A single inference failure should not close the MJPEG stream.
                print("Frame detection error; continuing camera stream:", error)
                encoded, buffer = cv2.imencode(".jpg", resized)
                if encoded:
                    yield (
                        b"--frame\r\n"
                        b"Content-Type: image/jpeg\r\n\r\n"
                        + buffer.tobytes()
                        + b"\r\n"
                    )
                time.sleep(0.04)
                continue

            possible_matches = []
            for detection_index, detection in enumerate(detections):
                for track_id, track in tracks.items():
                    distance = get_match_distance(detection["bbox"], track["bbox"])
                    old_w, old_h = max(track["bbox"][2], 1), max(track["bbox"][3], 1)
                    new_w, new_h = max(detection["bbox"][2], 1), max(detection["bbox"][3], 1)
                    allowed = max(
                        MIN_MATCH_DISTANCE,
                        0.8 * max(
                            math.hypot(old_w, old_h),
                            math.hypot(new_w, new_h)
                        )
                    )
                    if distance <= allowed:
                        possible_matches.append((distance, detection_index, track_id))

            possible_matches.sort(key=lambda item: item[0])
            used_detections, used_tracks = set(), set()

            for _, detection_index, track_id in possible_matches:
                if detection_index in used_detections or track_id in used_tracks:
                    continue
                detections[detection_index]["track_id"] = track_id
                used_detections.add(detection_index)
                used_tracks.add(track_id)

            for detection in detections:
                track_id = detection["track_id"]

                if track_id is None:
                    track_id = next_track_id
                    next_track_id += 1
                    tracks[track_id] = {
                        "bbox": detection["bbox"],
                        "identity": detection["identity"],
                        "last_seen": current_time,
                        "unknown_since": (
                            current_time if detection["identity"] is None else None
                        ),
                        "alert_logged": False,
                        "session": None,
                        "event_id": None,
                        "last_score": detection["score"]
                    }
                    detection["track_id"] = track_id
                else:
                    track = tracks[track_id]
                    track["bbox"] = detection["bbox"]
                    track["last_seen"] = current_time
                    track["last_score"] = detection["score"]
                    update_tracking_session(track, current_time)

                    if track["identity"] is None and detection["identity"] is not None:
                        track["identity"] = detection["identity"]
                        track["unknown_since"] = None

                track = tracks[track_id]
                x, y, w, h = [int(value) for value in detection["bbox"]]

                if track["identity"] is not None:
                    status = f"Possible match: {track['identity']}"
                    color = (0, 255, 0)
                else:
                    elapsed = current_time - track["unknown_since"]

                    if elapsed >= UNKNOWN_CONFIRMATION:
                        status = "Review Required"
                        color = (0, 0, 255)

                        if not track["alert_logged"]:
                            track["alert_logged"] = True
                            try:
                                start_tracking_session(
                                    track, track["last_score"], resized, detection["bbox"]
                                )
                            except Exception as error:
                                # Logging/email setup must not take down camera video.
                                print("Could not create review session:", error)
                            if winsound is not None:
                                try:
                                    winsound.Beep(1000, 350)
                                except (RuntimeError, OSError):
                                    print("Could not play alert sound.")
                    else:
                        status = "Checking identity..."
                        color = (0, 165, 255)

                cv2.rectangle(resized, (x, y), (x + w, y + h), color, 2)
                cv2.putText(
                    resized, status, (x, max(y - 10, 25)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, color, 2
                )
                cv2.putText(
                    resized, f"Similarity: {detection['score']:.3f}",
                    (x, min(y + h + 25, 470)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.55, color, 2
                )

            expired = [
                track_id for track_id, track in tracks.items()
                if current_time - track["last_seen"] > ABSENCE_GRACE_SECONDS
            ]
            for track_id in expired:
                try:
                    end_tracking_session(tracks[track_id])
                except Exception as error:
                    print("Could not save ended session; camera continues:", error)
                finally:
                    del tracks[track_id]

            if camera_stop_event.is_set():
                break

            encoded, buffer = cv2.imencode(".jpg", resized)
            if encoded:
                yield (
                    b"--frame\r\n"
                    b"Content-Type: image/jpeg\r\n\r\n"
                    + buffer.tobytes()
                    + b"\r\n"
                )

            time.sleep(0.04)

    finally:
        # Session persistence must never prevent camera cleanup. A file-write
        # error while ending a session must not leave camera_lock permanently held.
        try:
            if "tracks" in locals():
                for track in tracks.values():
                    try:
                        end_tracking_session(track)
                    except Exception as error:
                        print("Could not finalize tracking session:", error)
        finally:
            # Always attempt to release the physical camera, then always release
            # the lock even if OpenCV raises while releasing the device.
            try:
                if camera is not None:
                    try:
                        camera.release()
                    except Exception as error:
                        print("Camera release raised an error:", error)
            finally:
                camera_lock.release()
                print("Camera released.")


@app.get("/camera-stream")
def camera_stream():
    return StreamingResponse(
        generate_frames(),
        media_type="multipart/x-mixed-replace; boundary=frame"
    )

if FRONTEND_DIST.is_dir():
    app.mount(
        "/",
        StaticFiles(
            directory=str(FRONTEND_DIST),
            html=True
        ),
        name="frontend"
    )
