import cv2
import json
from pathlib import Path

BASE_DIR = Path(__file__).parent
DATA_DIR = BASE_DIR / "face_data"

MODEL_PATH = BASE_DIR / "face_model.yml"
LABELS_PATH = BASE_DIR / "face_labels.json"

faces = []
labels = []
label_names = {}

if not DATA_DIR.exists():
    print("No registered faces found.")
    exit()

# Read each registered person's folder
person_folders = sorted(
    folder for folder in DATA_DIR.iterdir() if folder.is_dir()
)

if not person_folders:
    print("No registered people found.")
    exit()

for label, person_folder in enumerate(person_folders):
    person_name = person_folder.name
    label_names[str(label)] = person_name

    for image_path in person_folder.glob("*.jpg"):
        image = cv2.imread(str(image_path), cv2.IMREAD_GRAYSCALE)

        if image is None:
            continue

        image = cv2.resize(image, (200, 200))

        faces.append(image)
        labels.append(label)

if not faces:
    print("No valid face samples found.")
    exit()

# Train the LBPH recognizer
recognizer = cv2.face.LBPHFaceRecognizer_create()
recognizer.train(faces, __import__("numpy").array(labels))

# Save trained model and person labels
recognizer.save(str(MODEL_PATH))

with open(LABELS_PATH, "w") as file:
    json.dump(label_names, file, indent=4)

print("\nFace training completed successfully!")
print("People trained:", len(label_names))
print("Face samples used:", len(faces))
print("Model saved:", MODEL_PATH)
print("Labels saved:", LABELS_PATH)