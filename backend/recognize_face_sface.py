
import cv2
import numpy as np
import json
import requests
import winsound
import time
from pathlib import Path
from datetime import datetime

BASE_DIR = Path(__file__).parent
MODEL_DIR = BASE_DIR / "models"
DATA_DIR = BASE_DIR / "sface_data"

EMBEDDINGS_FILE = DATA_DIR / "embeddings.npz"
LABELS_FILE = DATA_DIR / "labels.json"

SIMILARITY_THRESHOLD = 0.50
RESET_DELAY = 3
API_URL = "http://127.0.0.1:8000/events"

# Load models
detector = cv2.FaceDetectorYN_create(
    str(MODEL_DIR / "face_detection_yunet_2023mar.onnx"),
    "",
    (320, 320)
)

recognizer = cv2.FaceRecognizerSF_create(
    str(MODEL_DIR / "face_recognition_sface_2021dec.onnx"),
    ""
)

# Load registered embeddings
data = np.load(EMBEDDINGS_FILE)
registered_embeddings = data["embeddings"]

with open(LABELS_FILE, "r") as file:
    labels = json.load(file)

if len(registered_embeddings) != len(labels):
    raise ValueError("Embeddings and labels do not match.")

camera = cv2.VideoCapture(0)

if not camera.isOpened():
    raise RuntimeError("Could not open camera.")

print("SFace monitoring started.")
print("Press Q to stop.")

alert_active = False
last_review_time = 0

while True:
    success, frame = camera.read()

    if not success:
        print("Could not read camera frame.")
        break

    height, width = frame.shape[:2]
    detector.setInputSize((width, height))

    _, faces = detector.detect(frame)

    review_required = False

    if faces is not None:
        for face in faces:
            aligned = recognizer.alignCrop(frame, face)
            embedding = recognizer.feature(aligned)

            scores = []

            for registered in registered_embeddings:
                score = recognizer.match(
                    embedding,
                    registered.reshape(1, -1),
                    cv2.FaceRecognizerSF_FR_COSINE
                )
                scores.append(float(score))

            best_index = int(np.argmax(scores))
            best_score = scores[best_index]

            x, y, w, h = face[:4].astype(int)

            if best_score >= SIMILARITY_THRESHOLD:
                status = f"Possible match: {labels[best_index]}"
                color = (0, 255, 0)
            else:
                status = "Review Required"
                color = (0, 0, 255)
                review_required = True

            cv2.rectangle(
                frame,
                (x, y),
                (x + w, y + h),
                color,
                2
            )

            cv2.putText(
                frame,
                status,
                (x, max(y - 10, 25)),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.65,
                color,
                2
            )

            cv2.putText(
                frame,
                f"Similarity: {best_score:.3f}",
                (x, y + h + 25),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.6,
                color,
                2
            )

    current_time = time.time()

    # Trigger one alert when review is first required
    if review_required:
        last_review_time = current_time

        if not alert_active:
            alert_active = True

            event = {
                "event": "Face requires review",
                "status": "Review Required",
                "confidence": None,
                "timestamp": datetime.now().isoformat()
            }

            try:
                response = requests.post(
                    API_URL,
                    json=event,
                    timeout=3
                )

                print("Event response:", response.json())

            except requests.RequestException as error:
                print("Could not send event:", error)

            winsound.Beep(1000, 350)
            print("Review alert triggered.")

    # Reset after the review-required face disappears
    elif alert_active and current_time - last_review_time >= RESET_DELAY:
        alert_active = False
        print("Alert reset.")

    cv2.imshow("SFace Recognition System", frame)

    if cv2.waitKey(1) & 0xFF == ord("q"):
        break

camera.release()
cv2.destroyAllWindows()

print("Monitoring stopped.")
