
import cv2
import numpy as np
import json
import time
import shutil
import os

from app_paths import (
    MODEL_DIR,
    DATA_DIR,
    EMBEDDINGS_FILE,
    LABELS_FILE,
)

# --------------------------------------------------
# SETTINGS
# --------------------------------------------------

TOTAL_SAMPLES = 36
CAPTURE_INTERVAL = 0.30
MINIMUM_SAMPLES = 24

MIN_FACE_SIZE = 80
MIN_BLUR_SCORE = 35
MAX_REGISTRATION_TIME = 120

POSITIONS = [
    "LOOK STRAIGHT",
    "TURN SLIGHTLY LEFT",
    "TURN SLIGHTLY RIGHT",
    "LOOK SLIGHTLY UP",
    "LOOK SLIGHTLY DOWN"
]


# --------------------------------------------------
# REGISTRATION FUNCTION
# --------------------------------------------------

def register_volunteer(name, consent, camera_index=0):

    name = name.strip()

    if not name:
        return {
            "success": False,
            "message": "Name cannot be empty."
        }

    if not consent:
        return {
            "success": False,
            "message": "Consent is required."
        }

    DATA_DIR.mkdir(parents=True, exist_ok=True)

    # Load existing labels
    if LABELS_FILE.exists():

        with open(LABELS_FILE, "r", encoding="utf-8") as file:
            labels = json.load(file)

    else:
        labels = []

    if name.lower() in [label.lower() for label in labels]:

        return {
            "success": False,
            "message": "This name is already registered."
        }

    # Check model files
    detector_model = MODEL_DIR / "face_detection_yunet_2023mar.onnx"
    recognizer_model = MODEL_DIR / "face_recognition_sface_2021dec.onnx"

    if not detector_model.exists() or not recognizer_model.exists():

        return {
            "success": False,
            "message": "Face recognition model files are missing."
        }

    # Load models
    detector = cv2.FaceDetectorYN_create(
        str(detector_model),
        "",
        (320, 320)
    )

    recognizer = cv2.FaceRecognizerSF_create(
        str(recognizer_model),
        ""
    )

    # Open camera
    if os.name == "nt":
        camera = cv2.VideoCapture(camera_index, cv2.CAP_DSHOW)
        if not camera.isOpened():
            camera.release()
            camera = cv2.VideoCapture(camera_index)
    else:
        camera = cv2.VideoCapture(camera_index)

    if not camera.isOpened():

        camera.release()

        return {
            "success": False,
            "message": "Could not open camera."
        }

    embeddings = []
    status = "Position your face in the centre"

    cancelled = False
    camera_failed = False

    start_time = time.time()
    last_capture_time = 0

    print(f"\nRegistration started for {name}.")

    try:

        while len(embeddings) < TOTAL_SAMPLES:

            # Prevent registration from running indefinitely
            if time.time() - start_time > MAX_REGISTRATION_TIME:
                status = "Registration time limit reached"
                break

            success, frame = camera.read()

            if not success:
                status = "Camera frame unavailable"
                camera_failed = True
                break

            height, width = frame.shape[:2]

            detector.setInputSize((width, height))

            _, faces = detector.detect(frame)

            # Determine face position instruction
            position_index = min(
                int(len(embeddings) * len(POSITIONS) / TOTAL_SAMPLES),
                len(POSITIONS) - 1
            )

            position_text = POSITIONS[position_index]

            current_time = time.time()

            # Attempt capture at configured interval
            if current_time - last_capture_time >= CAPTURE_INTERVAL:

                last_capture_time = current_time

                if faces is None or len(faces) == 0:

                    status = "No face detected"

                elif len(faces) > 1:

                    status = "Only one volunteer should be in view"

                else:

                    face = faces[0]

                    x, y, w, h = face[:4].astype(int)

                    if w < MIN_FACE_SIZE or h < MIN_FACE_SIZE:

                        status = "Move slightly closer to the camera"

                    else:

                        x1 = max(0, x)
                        y1 = max(0, y)
                        x2 = min(width, x + w)
                        y2 = min(height, y + h)

                        face_crop = frame[y1:y2, x1:x2]

                        if face_crop.size == 0:

                            status = "Invalid face frame - retrying"

                        else:

                            gray_face = cv2.cvtColor(
                                face_crop,
                                cv2.COLOR_BGR2GRAY
                            )

                            blur_score = cv2.Laplacian(
                                gray_face,
                                cv2.CV_64F
                            ).var()

                            if blur_score < MIN_BLUR_SCORE:

                                status = "Image blurry - retrying"

                            else:

                                aligned = recognizer.alignCrop(
                                    frame,
                                    face
                                )

                                embedding = recognizer.feature(aligned)

                                embeddings.append(
                                    embedding.flatten()
                                )

                                status = "Sample captured successfully"

                    cv2.rectangle(
                        frame,
                        (x, y),
                        (x + w, y + h),
                        (0, 255, 0),
                        2
                    )

            # Display registration information
            cv2.rectangle(
                frame,
                (0, 0),
                (width, 125),
                (25, 25, 25),
                -1
            )

            cv2.putText(
                frame,
                f"SECUREVISION | REGISTERING: {name}",
                (15, 25),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.6,
                (0, 255, 180),
                2
            )

            cv2.putText(
                frame,
                position_text,
                (15, 55),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.65,
                (255, 255, 255),
                2
            )

            cv2.putText(
                frame,
                f"Samples: {len(embeddings)}/{TOTAL_SAMPLES}",
                (15, 85),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.65,
                (0, 255, 0),
                2
            )

            cv2.putText(
                frame,
                status,
                (15, 112),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.5,
                (0, 200, 255),
                1
            )

            cv2.imshow(
                "SECUREVISION - Face Registration",
                frame
            )

            if cv2.waitKey(1) & 0xFF == ord("q"):

                cancelled = True
                break

    finally:

        camera.release()
        cv2.destroyAllWindows()

    # --------------------------------------------------
    # REGISTRATION RESULT CHECK
    # --------------------------------------------------

    if cancelled:

        return {
            "success": False,
            "message": "Registration cancelled."
        }

    if camera_failed:

        return {
            "success": False,
            "message": (
                f"Camera stopped unexpectedly. "
                f"Collected {len(embeddings)} usable samples."
            )
        }

    if len(embeddings) < MINIMUM_SAMPLES:

        return {
            "success": False,
            "message": (
                f"Only {len(embeddings)} usable samples collected. "
                f"At least {MINIMUM_SAMPLES} are required."
            )
        }

    # --------------------------------------------------
    # LOAD EXISTING EMBEDDINGS
    # --------------------------------------------------

    if EMBEDDINGS_FILE.exists():

        old_data = np.load(EMBEDDINGS_FILE)

        try:
            old_embeddings = list(old_data["embeddings"])
        finally:
            old_data.close()

    else:
        old_embeddings = []

    # --------------------------------------------------
    # COMBINE NEW AND EXISTING DATA
    # --------------------------------------------------

    all_embeddings = old_embeddings + embeddings

    updated_labels = labels + [name] * len(embeddings)

    combined_embeddings = np.array(
        all_embeddings,
        dtype=np.float32
    )

    # --------------------------------------------------
    # BACKUP EXISTING FILES
    # --------------------------------------------------

    if EMBEDDINGS_FILE.exists():

        shutil.copy2(
            EMBEDDINGS_FILE,
            EMBEDDINGS_FILE.with_suffix(".backup.npz")
        )

    if LABELS_FILE.exists():

        shutil.copy2(
            LABELS_FILE,
            LABELS_FILE.with_suffix(".backup.json")
        )

    # --------------------------------------------------
    # SAVE UPDATED DATA
    # --------------------------------------------------

    temp_embeddings = DATA_DIR / "embeddings.tmp.npz"
    temp_labels = DATA_DIR / "labels.tmp.json"

    try:

        np.savez_compressed(
            temp_embeddings,
            embeddings=combined_embeddings
        )

        with open(
            temp_labels,
            "w",
            encoding="utf-8"
        ) as file:

            json.dump(updated_labels, file, indent=4)

        os.replace(temp_embeddings, EMBEDDINGS_FILE)
        os.replace(temp_labels, LABELS_FILE)

    finally:

        if temp_embeddings.exists():
            temp_embeddings.unlink()

        if temp_labels.exists():
            temp_labels.unlink()

    return {
        "success": True,
        "message": "Registration successful.",
        "name": name,
        "samples_saved": len(embeddings),
        "total_samples": len(updated_labels)
    }


# --------------------------------------------------
# STANDALONE TESTING
# --------------------------------------------------

if __name__ == "__main__":

    name = input("Enter volunteer name: ").strip()

    consent = input(
        "Has this volunteer agreed to face registration? (yes/no): "
    ).strip().lower() == "yes"

    result = register_volunteer(name, consent)

    print("\n", result)
