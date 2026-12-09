"""CEW still-image benchmark, using the two face archives distributed by the authors.

Extract the original-resolution and 100x100 archives under datasets/cew, then run
python dataset_tests/test_cew.py. One static-image detector, without CLAHE, measures
raw eye aspect ratios. There is no per-driver calibration or alarm timing for stills.

F. Song et al., Eyes Closeness Detection from Still Images with Multi-scale
Histograms of Principal Oriented Gradients, Pattern Recognition (2014).
Dataset page: https://parnec.nuaa.edu.cn/_upload/tpl/02/db/731/template731/pages/xtan/ClosedEyeDatabases.html
CEW images and error examples are for local, non-commercial research.
"""
import argparse
import csv
import hashlib
import io
import re
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from sklearn.metrics import roc_auc_score, roc_curve

from camera_eval import RESULTS, ROOT, atomic_text, pct, row, write_results
from eye_features import DriverCamera


@dataclass
class Face:
    path: Path
    closed: bool
    group: str
    eye: float | None = None


def read_faces(directory, closed):
    faces = []
    for image in sorted(directory.glob("*.jpg")):
        # The closed archive can have several face crops from one source photo.
        # The open archive retains LFW identities before the numeric image suffix.
        pattern = r"(closed_eye_\d+)\..+_face_\d+" if closed else r"(.+)_\d+"
        match = re.fullmatch(pattern, image.stem, re.I)
        if not match:
            raise ValueError(f"Cannot determine CEW identity/source for {image}")
        faces.append(Face(image, closed, match[1].casefold()))
    return faces


def measure(camera, faces, warped):
    for face in faces:
        image = cv2.imread(str(face.path))
        if image is None:
            raise ValueError(f"Unreadable CEW image: {face.path}")
        if warped and image.shape[:2] != (100, 100):
            raise ValueError(f"Unexpected dimensions in CEW 100x100: {face.path}")
        face.eye = camera.measure(image)[0]


def heldout_split(faces):
    # A reproducible half of the groups of each class, chosen without the scores.
    test = set()
    for closed in (True, False):
        groups = {f.group for f in faces if f.closed == closed}
        groups = sorted(groups, key=lambda g: hashlib.sha256(g.encode()).digest())
        test.update(groups[len(groups) // 2:])
    return [f for f in faces if f.group not in test], [f for f in faces if f.group in test]


def pick_threshold(faces):
    scored = [f for f in faces if f.eye is not None]
    if len({f.closed for f in scored}) != 2:
        return None
    fpr, tpr, thresholds = roc_curve([f.closed for f in scored], [-f.eye for f in scored],
                                     drop_intermediate=False)
    valid = np.flatnonzero(np.isfinite(thresholds))
    # Maximise balanced accuracy. For a tie use the lower false-positive rate.
    best = valid[np.argmax((tpr - fpr)[valid])]
    return float(-thresholds[best])


def coverage(condition, faces):
    found = sum(f.eye is not None for f in faces)
    note = f"{len({f.group for f in faces})} source-photo or LFW identity groups. CEW reports one subject per face."
    return row(condition, "face_detected_pct", pct(found, len(faces)), "%", found,
               len(faces), len(faces), notes=note)


def score_warped(faces):
    train, test = heldout_split(faces)
    threshold = pick_threshold(train)
    detected = [f for f in test if f.eye is not None]
    rows = [coverage("warped100_all", faces), coverage("warped100_train", train),
            coverage("warped100_test", test)]
    for label, closed in [("closed", True), ("open", False)]:
        rows.append(coverage(f"warped100_test_{label}", [f for f in test if f.closed == closed]))
    rows.append(row("warped100_train", "raw_eye_cutoff", threshold, "eye aspect ratio",
                    denominator=sum(f.eye is not None for f in train), people=len(train),
                    notes="Selected on training detections by maximum balanced accuracy; eyes closed if EAR <= cutoff."))
    auc = None
    if len({f.closed for f in detected}) == 2:
        auc = float(roc_auc_score([f.closed for f in detected], [-f.eye for f in detected]))
    rows.append(row("warped100_test", "auc", None if auc is None else round(auc, 6),
                    "AUC", denominator=len(detected), people=len(detected),
                    notes="Held-out detected faces. Missing faces are counted in face_detected_pct."))
    cases = defaultdict(list)
    for label, closed, metric in [("closed", True, "closed_recall_pct"), ("open", False, "open_false_positive_pct")]:
        subset = [f for f in test if f.closed == closed]
        scored = [f for f in subset if f.eye is not None]
        hits = None if threshold is None else sum(f.eye <= threshold for f in scored)
        rows.append(row(f"warped100_test_{label}", metric, None if hits is None else pct(hits, len(scored)),
                        "%", hits, len(scored), len(scored), notes="Among detected faces of this class."))
        if closed:
            rows.append(row("warped100_test_closed", "end_to_end_closed_recall_pct",
                            None if hits is None else pct(hits, len(subset)), "%",
                            hits, len(subset), len(subset), notes="A missing face is a missed closed-eye example."))
        for face in subset:
            if face.eye is None:
                cases[f"{label}_no_face"].append(face)
            elif threshold is not None and (face.eye <= threshold) != closed:
                cases[f"{label}_wrong"].append(face)
    return rows, cases


def save_examples(folder, cases):
    # Rotate across error types to include both missed faces and wrong predictions.
    chosen = []
    for i in range(max((len(v) for v in cases.values()), default=0)):
        for reason, faces in sorted(cases.items()):
            if i < len(faces):
                chosen.append((reason, faces[i]))
        if len(chosen) >= 20:
            break
    folder.mkdir(parents=True, exist_ok=True)
    sheet = np.zeros((4 * 135, 5 * 160, 3), np.uint8)
    table = io.StringIO(newline="")
    writer = csv.writer(table)
    writer.writerow(["case", "reason", "image", "source_group", "raw_eye"])
    for i, (reason, face) in enumerate(chosen[:20]):
        y, x = 135 * (i // 5), 160 * (i % 5)
        sheet[y:y + 100, x + 30:x + 130] = cv2.imread(str(face.path))
        cv2.putText(sheet, f"{i + 1}. {reason}", (x + 2, y + 120), cv2.FONT_HERSHEY_SIMPLEX,
                    .43, (255, 255, 255), 1, cv2.LINE_AA)
        writer.writerow([i + 1, reason, face.path.name, face.group, face.eye])
    if not cv2.imwrite(str(folder / "heldout_examples.jpg"), sheet):
        raise OSError("Could not save CEW review images")
    atomic_text(folder / "heldout_examples.csv", table.getvalue())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=ROOT / "datasets" / "cew")
    parser.add_argument("--results", type=Path, default=RESULTS)
    args = parser.parse_args()
    raw = read_faces(args.data / "dataset_B_FacialImages_highResolution", closed=True)
    warped_root = args.data / "dataset_B_FacialImages"
    closed = read_faces(warped_root / "ClosedFace", closed=True)
    opened = read_faces(warped_root / "OpenFace", closed=False)
    if not raw and not (closed and opened):
        parser.error("Extract the original-resolution and/or 100x100 CEW face archives under --data.")
    if bool(closed) != bool(opened):
        parser.error("The 100x100 archive must contain both OpenFace and ClosedFace.")
    rows = []
    with closing(DriverCamera(backend="mediapipe", static_image_mode=True)) as camera:
        if raw:
            measure(camera, raw, warped=False)
            rows.append(coverage("raw_all_closed", raw))
            rows.append(row("raw_all_closed", "auc", unit="AUC",
                            notes="Official original-resolution archive has closed faces only."))
            print(f"Measured {len(raw)} original-resolution closed faces.", flush=True)
        if closed and opened:
            faces = closed + opened
            measure(camera, faces, warped=True)
            scored, cases = score_warped(faces)
            rows.extend(scored)
            save_examples(args.results / "cew_errors", cases)
    write_results("cew", "mediapipe", rows, path=args.results / "camera_results.csv")
    for result in rows:
        if result["value"] is not None:
            print(result["condition"], result["metric"], result["value"], result["unit"])


if __name__ == "__main__":
    main()
