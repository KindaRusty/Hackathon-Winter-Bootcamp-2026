"""Freeze measured deployment settings and make a versioned, portable camera ZIP."""
import argparse
from datetime import datetime
import json
from pathlib import Path
import subprocess
import sys
from zipfile import ZIP_DEFLATED, ZipFile

from camera_eval import RESULTS, atomic_text


HERE = Path(__file__).resolve().parent
FILES = ("driver_vision.py", "eye_state.py", "person.py", "benchmark_vision.py", "laptop_camera.py",
         "models/eye_state.onnx", "models/person.onnx",
         "eye_features.py", "onnx_landmarks.py", "demo_webcam.py", "sample_events.jsonl",
         "benchmark_board.py", "benchmark_face.jpg", "camera_eval.py", "README.md",
         "models/face_landmark.onnx", "models/detector.onnx", "models/LICENSE-MediaPipe.txt",
         "models/README.md")


def profile(results):
    data = {}
    for backend in ("mediapipe", "onnx"):
        entry = dict(clahe=False, brightness_threshold=35.0, turn_threshold=0.25)
        light = results / f"camera_settings_{backend}.json"
        if light.exists():
            settings = json.loads(light.read_text(encoding="utf-8"))
            for key in ("brightness_threshold", "clahe"):
                entry[key] = settings[key]
        team = results / f"test3_{backend}_folds.json"
        if team.exists():
            team_data = json.loads(team.read_text(encoding="utf-8"))
            if "final_turn_threshold" in team_data:
                entry["turn_threshold"] = team_data["final_turn_threshold"]
        data[backend] = entry
    return json.dumps(data, indent=2) + "\n"


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--results", type=Path, default=RESULTS)
    p.add_argument("--refresh-team", action="store_true",
                   help="Repeat both test 3 runs and the backend comparison before packaging")
    p.add_argument("--cache", type=Path, default=HERE.parent / ".driveguard" / "feature-cache")
    args = p.parse_args()
    args.results.mkdir(parents=True, exist_ok=True)
    if args.refresh_team:
        common = ["--results", str(args.results), "--cache", str(args.cache)]
        for backend in ("mediapipe", "onnx"):
            subprocess.run([sys.executable, str(HERE / "test_team_eyes.py"),
                            "--backend", backend, *common], check=True)
        subprocess.run([sys.executable, str(HERE / "compare_backends.py"), *common], check=True)
    settings = profile(args.results)
    entries = [name for name in FILES if name != "sample_events.jsonl" or (HERE / name).is_file()]
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    path = args.results / f"DriveGuard-camera-{timestamp}.zip"
    # Validate inputs before publishing the snapshot. Each package keeps its own settings.
    for name in entries:
        if not (HERE / name).is_file():
            raise FileNotFoundError(name)
    partial = path.with_suffix(".partial")
    with ZipFile(partial, "x", ZIP_DEFLATED) as archive:
        for name in entries:
            archive.write(HERE / name, "camera/" + name)
        archive.writestr("camera/camera_profile.json", settings)
    atomic_text(HERE / "camera_profile.json", settings)
    partial.rename(path)
    print(path)


if __name__ == "__main__":
    main()

