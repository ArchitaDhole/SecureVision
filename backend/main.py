from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse, FileResponse
from datetime import datetime
from pathlib import Path
from threading import Lock, Event
import json
import cv2
import numpy as np
import time
import math
import uuid
import sys
from fastapi.staticfiles import StaticFiles

try:
    import winsound
except ImportError:
    winsound = None

from register_face_sface import register_volunteer

app = FastAPI(
    title="SECUREVISION",
    description="AI-Based CCTV Security Monitoring System",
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
TRACK_TIMEOUT = 2.0
UNKNOWN_CONFIRMATION = 1.5
MIN_MATCH_DISTANCE = 60
ALERT_COOLDOWN_SECONDS = 2.5
CAMERA_RECONNECT_LIMIT = 3
CAMERA_RECONNECT_DELAY = 1.0

camera_lock = Lock()
events_lock = Lock()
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


# -------------------- CAMERA CONTROL --------------------

@app.get("/camera/status")
def get_camera_status():
    return {
        "camera_in_use": camera_lock.locked(),
        "stop_requested": camera_stop_event.is_set(),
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

def log_review_event(score, frame, bbox):
    capture_filename = save_review_capture(frame, bbox)
    rounded_score = round(float(score), 3)

    event = {
        "event": "Face requires review",
        "status": "Review Required",
        "similarity": rounded_score,
        "score_type": "SFace cosine similarity",
        "timestamp": datetime.now().isoformat(),
        "capture_filename": capture_filename
    }

    append_event(event)
    print("Review event saved.")
    return event


def is_recent_same_area_alert(bbox, recent_alerts, now):
    """Spatial/time cooldown only; it does not identify or track a person."""
    center = get_center(bbox)
    _, _, width, height = bbox
    diagonal = math.hypot(width, height)

    for previous in recent_alerts:
        if now - previous["time"] > ALERT_COOLDOWN_SECONDS:
            continue

        old_center = previous["center"]
        old_diagonal = previous["diagonal"]
        distance = math.hypot(
            center[0] - old_center[0],
            center[1] - old_center[1]
        )

        size_ratio = diagonal / max(old_diagonal, 1)
        nearby = distance <= max(35, 0.35 * max(diagonal, old_diagonal))

        if nearby and 0.65 <= size_ratio <= 1.55:
            return True

    return False


def remember_alert_area(bbox, recent_alerts, now):
    center = get_center(bbox)
    _, _, width, height = bbox
    recent_alerts.append({
        "center": center,
        "diagonal": math.hypot(width, height),
        "time": now
    })
    recent_alerts[:] = [
        item for item in recent_alerts
        if now - item["time"] <= ALERT_COOLDOWN_SECONDS
    ]


# -------------------- CAMERA STREAM --------------------

def open_camera_with_retries():
    for attempt in range(1, CAMERA_RECONNECT_LIMIT + 1):
        if camera_stop_event.is_set():
            return None

        camera = cv2.VideoCapture(0)
        if camera.isOpened():
            print(f"Camera connected (attempt {attempt}).")
            return camera

        camera.release()
        print(f"Camera open attempt {attempt}/{CAMERA_RECONNECT_LIMIT} failed.")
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
        recent_alerts = []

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
                tracks.clear()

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

            detector.setInputSize((640, 480))
            _, faces = detector.detect(resized)

            detections = []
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
                        "last_score": detection["score"]
                    }
                    detection["track_id"] = track_id
                else:
                    track = tracks[track_id]
                    track["bbox"] = detection["bbox"]
                    track["last_seen"] = current_time
                    track["last_score"] = detection["score"]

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

                            if not is_recent_same_area_alert(
                                detection["bbox"], recent_alerts, current_time
                            ):
                                log_review_event(
                                    track["last_score"], resized, detection["bbox"]
                                )
                                remember_alert_area(
                                    detection["bbox"], recent_alerts, current_time
                                )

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
                if current_time - track["last_seen"] > TRACK_TIMEOUT
            ]
            for track_id in expired:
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
        if camera is not None:
            camera.release()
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
