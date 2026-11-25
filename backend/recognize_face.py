
import cv2
import json
import winsound
import requests
from pathlib import Path
from datetime import datetime
import time

BASE_DIR = Path(__file__).parent

MODEL_PATH = BASE_DIR / "face_model.yml"
LABELS_PATH = BASE_DIR / "face_labels.json"

API_URL = "http://127.0.0.1:8000/events"

CONFIDENCE_THRESHOLD = 75
RESET_DELAY = 3

if not MODEL_PATH.exists() or not LABELS_PATH.exists():
    print("Trained model or labels not found.")
    exit()

# Load recognition model
recognizer = cv2.face.LBPHFaceRecognizer_create()
recognizer.read(str(MODEL_PATH))

with open(LABELS_PATH, "r") as file:
    label_names = json.load(file)

# Load face detector
face_detector = cv2.CascadeClassifier(
    cv2.data.haarcascades +
    "haarcascade_frontalface_default.xml"
)

camera = cv2.VideoCapture(0)

if not camera.isOpened():
    print("Could not access webcam.")
    exit()


def record_alert(confidence):
    event = {
        "event": "Unverified face detected",
        "status": "Review required",
        "confidence": round(float(confidence), 2),
        "timestamp": datetime.now().isoformat(timespec="seconds")
    }

    print("\nSending security event to FastAPI...")

    try:
        response = requests.post(
            API_URL,
            json=event,
            timeout=3
        )

        response.raise_for_status()

        print("Event successfully saved to backend!")
        print("Server response:", response.json())

    except requests.RequestException as error:
        print("Could not send event to backend.")
        print("Error:", error)

    try:
        winsound.Beep(1000, 350)
    except RuntimeError:
        print("Warning sound could not be played.")


alert_active = False
last_unverified_time = 0

print("Security monitoring started!")
print("Connected API:", API_URL)
print("Press Q to quit.")

while True:
    success, frame = camera.read()

    if not success:
        print("Could not read camera frame.")
        break

    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    gray = cv2.equalizeHist(gray)

    faces = face_detector.detectMultiScale(
        gray,
        scaleFactor=1.1,
        minNeighbors=10,
        minSize=(90, 90)
    )

    unverified_detected = False
    current_confidence = None

    for (x, y, w, h) in faces:
        face = gray[y:y + h, x:x + w]
        face = cv2.resize(face, (200, 200))

        label, confidence = recognizer.predict(face)

        if confidence <= CONFIDENCE_THRESHOLD and str(label) in label_names:
            name = label_names[str(label)]
            status = f"Verified: {name}"
            color = (0, 255, 0)

        else:
            status = "Unverified - Review needed"
            color = (0, 0, 255)

            if not unverified_detected:
                current_confidence = confidence

            unverified_detected = True

        cv2.rectangle(
            frame, (x, y), (x + w, y + h), color, 2
        )

        cv2.putText(
            frame, status, (x, y - 10),
            cv2.FONT_HERSHEY_SIMPLEX, 0.6, color, 2
        )

    current_time = time.monotonic()

    if unverified_detected:
        last_unverified_time = current_time

        if not alert_active:
            record_alert(current_confidence)
            alert_active = True

    elif alert_active and current_time - last_unverified_time > RESET_DELAY:
        alert_active = False
        print("Alert reset. Monitoring continues.")

    if alert_active:
        cv2.putText(
            frame,
            "WARNING: REVIEW REQUIRED",
            (20, 40),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.8,
            (0, 0, 255),
            2
        )

    cv2.imshow("DTI - Security Monitoring", frame)

    if cv2.waitKey(1) & 0xFF == ord("q"):
        break

camera.release()
cv2.destroyAllWindows()

print("Monitoring stopped.")
