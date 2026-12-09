"""Compare per-frame eye decisions on identical input, including one-sided loss of coverage."""
import argparse
from collections import defaultdict
from contextlib import closing
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

import numpy as np

from camera_eval import (COS, TEAM, RESULTS, camera_settings, cos_clips, frames, measurements, pct, row,
                         team_clips, write_results)


def recording_list(args):
    cos = [("test1", clip) for clip in cos_clips(args.cos)]
    team = [("test3", clip) for clip in team_clips(args.team)]
    return cos + team


def decide(args, backend):
    from eye_features import DriverCamera
    settings = camera_settings("mediapipe", args.results)
    cos_settings = args.results / "camera_settings_mediapipe.json"
    held_cos = json.loads(cos_settings.read_text(encoding="utf-8")).get("person_held_out", {}) if cos_settings.is_file() else {}
    team_settings = args.results / "test3_mediapipe_folds.json"
    held_team = {}
    if team_settings.is_file():
        team = json.loads(team_settings.read_text(encoding="utf-8"))
        held_team = {item["source"]: item["turn_threshold"] for item in team.get("held_out", [])}
    arrays = {}
    for test, clip in recording_list(args):
        params = dict(settings, turn_threshold=.25)
        if test == "test1":
            params.update(held_cos.get(clip.person, {}))
            key = test + "/" + clip.path.relative_to(args.cos).as_posix()
        else:
            source = clip.path.relative_to(args.team).as_posix()
            if source not in held_team:
                continue  # Training-only or pending recordings are never counted as held-out parity.
            params["turn_threshold"] = held_team[source]
            key = test + "/" + source
        values = []
        raw = measurements(clip, backend, params["clahe"], args.max_fps, args.width, args.cache)
        with closing(DriverCamera(backend=backend, **params)) as camera:
            for t, eye, turn, brightness in raw:
                info, _ = camera.update(eye, turn, brightness, t)
                closed = info["closed"]
                values.append((t, int(info["face"]), -1 if closed is None else int(closed)))
        arrays[key] = np.asarray(values, dtype=np.float64)
        if args.onnx_python or args.worker_output:
            # Separate Python environments can ship different decoders or resize implementations.
            # Fingerprint the full stream without writing source pixels to disk.
            digest = hashlib.sha256()
            for _, frame in frames(clip, args.max_fps, args.width):
                digest.update(frame)
            arrays["sha256/" + key] = np.frombuffer(digest.digest(), dtype=np.uint8)
        print(f"{backend} {key}", flush=True)
    return arrays


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--cos", type=Path, default=COS)
    p.add_argument("--team", type=Path, default=TEAM)
    p.add_argument("--width", type=int, default=640)
    p.add_argument("--max-fps", type=float, default=0)
    p.add_argument("--results", type=Path, default=RESULTS)
    p.add_argument("--cache", type=Path, help="Reuse numeric measurements from test 1")
    p.add_argument("--onnx-python", type=Path, help="Optional isolated interpreter for the ONNX backend")
    p.add_argument("--worker-output", type=Path, help=argparse.SUPPRESS)
    args = p.parse_args()
    if args.worker_output:
        np.savez_compressed(args.worker_output, **decide(args, "onnx"))
        return
    if not args.results.joinpath("camera_settings_mediapipe.json").is_file() and cos_clips(args.cos):
        p.error("Run test_team_videos.py with MediaPipe first, to freeze the held-out settings.")
    if team_clips(args.team) and not args.results.joinpath("test3_mediapipe_folds.json").is_file():
        p.error("Run test_team_eyes.py with MediaPipe first, to freeze the held-out settings.")
    clips = recording_list(args)
    if not clips:
        p.error("No COS30082 live or completed team recordings found.")
    mp = decide(args, "mediapipe")
    if args.onnx_python:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "decisions.npz"
            command = [str(args.onnx_python), str(Path(__file__).resolve()),
                            "--worker-output", str(path), "--cos", str(args.cos), "--team", str(args.team),
                            "--width", str(args.width), "--results", str(args.results)]
            if args.max_fps:
                command.extend(("--max-fps", str(args.max_fps)))
            if args.cache:
                command.extend(("--cache", str(args.cache)))
            subprocess.run(command, check=True)
            with np.load(path, allow_pickle=False) as archive:
                onnx = {k: archive[k] for k in archive.files}
    else:
        onnx = decide(args, "onnx")
    if set(mp) != set(onnx):
        raise ValueError("Source recording set changed during comparison.")
    groups = defaultdict(list)
    for test, clip in clips:
        key = test + "/" + clip.path.relative_to(args.cos if test == "test1" else args.team).as_posix()
        if key not in mp:
            continue
        if args.onnx_python and not np.array_equal(mp["sha256/" + key], onnx["sha256/" + key]):
            raise ValueError(f"Decoded pixels differ for {clip.path}. Use one environment with both backends.")
        a, b = mp[key], onnx[key]
        if a.shape != b.shape or not np.array_equal(a[:, 0], b[:, 0]):
            raise ValueError(f"Frame times differ for {clip.path}")
        for condition in (test, f"{test}/{clip.light}"):
            groups[condition].append((clip, a[:, 1:], b[:, 1:]))
    rows = []
    for condition, group in groups.items():
        a = np.vstack([x for _, x, _ in group])
        b = np.vstack([x for _, _, x in group])
        x, y = a[:, 1], b[:, 1]
        common = (x >= 0) & (y >= 0)
        union = (x >= 0) | (y >= 0)
        agree = common & (x == y)
        note = f"Identical source frames and MediaPipe-held-out settings. max_fps={args.max_fps}, width={args.width}."
        def add(metric, hit, total):
            rows.append(row(condition, metric, pct(hit, total), "%", int(hit), int(total),
                            len({c.person for c, _, _ in group}), len(group), note))
        add("face_mediapipe", sum(a[:, 0]), len(x))
        add("face_onnx", sum(b[:, 0]), len(x))
        add("both_classified", common.sum(), len(x))
        add("eye_agreement_on_jointly_classified", agree.sum(), common.sum())
        add("eye_agreement_on_either_classified", agree.sum(), union.sum())
        for v, label in ((0, "open"), (1, "closed")):
            add("matches_mediapipe_" + label, (agree & (x == v)).sum(), (x == v).sum())
    if "test3" not in groups:
        rows.append(row("test3", "eye_agreement_on_either_classified", None, "%",
                        notes="Pending held-out team footage."))
    write_results("parity", "onnx_vs_mediapipe", rows, args.results / "camera_results.csv")
    compared = sum(not key.startswith("sha256/") for key in mp)
    print(f"Compared {compared} clips. Decisions before calibration or with poor visibility are unclassified.")


if __name__ == "__main__":
    main()
