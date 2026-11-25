import cv2
import re
from pathlib import Path

# Ask for registration details
name = input("Enter the volunteer's name: ").strip()

if not name:
    print("Name cannot be empty.")
    exit()

consent = input(
    f"Has {name} agreed to register their face for this demo? (yes/no): "
).strip().lower()

if consent != "yes":
    print("Registration cancelled.")
    exit()

# Create a safe folder name
safe_name = re.sub(r"[^a-zA-Z0-9_-]", "_", name)

save_path = Path(__file__).parent / "face_data" / safe_name

if save_path.exists():
    print("This person is already registered. Use a different name.")
    exit()

save_path.mkdir(parents=True)

# Load face detector
face_detector = cv2.CascadeClassifier(
    cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
)

if face_detector.empty():
    print("Error: Face detector could not be loaded.")
    exit()

# Connect webcam
camera = cv2.VideoCapture(0)

if not camera.isOpened():
    print("Could not access webcam.")
    exit()

print("\nRegistration started!")
print("Look at the camera and move your face slightly.")
print("Press Q to cancel.\n")

sample_count = 0
frame_count = 0
total_samples = 30

while sample_count < total_samples:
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

    if len(faces) > 0:
        # Select the largest detected face
        x, y, w, h = max(faces, key=lambda face: face[2] * face[3])

        cv2.rectangle(
            frame, (x, y), (x + w, y + h), (0, 255, 0), 2
        )

        frame_count += 1

        # Save one sample every 5 frames
        if frame_count % 5 == 0:
            face = gray[y:y + h, x:x + w]
            face = cv2.resize(face, (200, 200))

            sample_count += 1
            image_path = save_path / f"{sample_count}.jpg"
            cv2.imwrite(str(image_path), face)

    cv2.putText(
        frame,
        f"Samples: {sample_count}/{total_samples}",
        (20, 40),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.8,
        (0, 255, 0),
        2
    )

    cv2.imshow("DTI - Face Registration", frame)

    if cv2.waitKey(1) & 0xFF == ord("q"):
        break

camera.release()
cv2.destroyAllWindows()

if sample_count == total_samples:
    print(f"\nRegistration successful for {name}!")
    print(f"Face samples saved in: {save_path}")
else:
    print("\nRegistration incomplete.")
    print("You can run the program again.")