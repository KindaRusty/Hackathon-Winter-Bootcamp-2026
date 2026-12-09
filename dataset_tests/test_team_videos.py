"""Test 1. Compare raw images and CLAHE on the COS30082 live recordings."""
import argparse
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from contextlib import ExitStack, closing
import json
from pathlib import Path

import numpy as np

from camera_eval import COS, atomic_text, common_args, cos_clips, frames, measurements, pct, row, write_results


def review_clips(clips, root, target):
    """Review original videos locally; save only times of deliberate actions."""
    import cv2
    reviewed = json.loads(target.read_text(encoding="utf-8")) if target.exists() else {}
    window = "DriveGuard - COS30082 review"
    try:
        for clip in clips:
            key = clip.path.relative_to(root).as_posix()
            if key in reviewed:
                continue
            while True:
                print(f"Reviewing {key} (about 2x speed).", flush=True)
                for t, frame in frames(clip, 10, 800):
                    cv2.putText(frame, f"{clip.path.stem}   {t:.1f}s   SPACE pause | Q quit",
                                (8, 27), cv2.FONT_HERSHEY_SIMPLEX, .63, (80, 245, 255), 2)
                    cv2.imshow(window, frame)
                    action = cv2.waitKey(45) & 255
                    if action == ord(" "):
                        action = cv2.waitKey(0) & 255
                    if action in (ord("q"), ord("Q"), 27) or cv2.getWindowProperty(window, cv2.WND_PROP_VISIBLE) < 1:
                        return
                answer = input("Deliberate-action intervals in seconds (e.g. 3.4-5.2,7-10); "
                               "Enter = none, R = replay, Q = quit: ").strip()
                if answer.casefold() == "q":
                    return
                if answer.casefold() == "r":
                    continue
                try:
                    intervals = [[float(x) for x in part.split("-")] for part in answer.split(",") if part.strip()]
                    if any(len(pair) != 2 or not 0 <= pair[0] < pair[1] <= t + .2 for pair in intervals):
                        raise ValueError
                except ValueError:
                    print("Invalid interval. Replaying clip.")
                    continue
                reviewed[key] = intervals
                atomic_text(target, json.dumps(reviewed, indent=2))
                break
    finally:
        cv2.destroyAllWindows()


def extract(args):
    import cv2
    clip, backend, fps, width, cache = args
    cv2.setNumThreads(1)
    return clip.path, {mode: measurements(clip, backend, mode, fps, width, cache)
                       for mode in (False, True)}


def threshold(clips, features):
    # Keep at least 99% of the observed face brightness distribution in each usable light.
    tails = []
    for light in ("bright", "dim"):
        samples = [b for clip in clips if clip.light == light
                   for _, eye, _, b in features[clip.path] if eye is not None]
        if samples:
            tails.append(np.percentile(samples, 1))
    return float(np.floor(min(tails))) if tails else 35.


def select_mode(clips, features):
    def rate(mode, light):
        # Give a short recording the same weight as a long one when choosing preprocessing.
        rates = []
        for clip in clips:
            if clip.light == light:
                values = features[mode][clip.path]
                rates.append(sum(eye is not None for _, eye, _, _ in values) / len(values))
        return np.mean(rates) if rates else 0.
    def score(mode):
        return (min(rate(mode, "bright"), rate(mode, "dim")),
                rate(mode, "dark"), not mode)
    return max((False, True), key=score)


def score_clip(camera, values, excluded):
    camera.calibrate()
    counts = defaultdict(float)
    events = []
    blind = False
    # Last frame receives the preceding sample duration for an exposure estimate.
    end = values[-1][0] + (values[-1][0] - values[-2][0] if len(values) > 1 else 0)
    for i, (t, eye, turn, brightness) in enumerate(values):
        info, emitted = camera.update(eye, turn, brightness, t)
        for name, when in emitted:
            if name in ("CAN_SEE", "CANNOT_SEE"):
                blind = name == "CANNOT_SEE"
            if name in ("EYES_CLOSED", "LOOK_AWAY") and not any(a <= when < b for a, b in excluded):
                counts[name] += 1
                events.append([name, round(when, 3)])
        dt = (values[i + 1][0] if i + 1 < len(values) else end) - t
        counts["frames"] += 1
        counts["face"] += eye is not None
        counts["brightness"] += brightness
        counts["cannot_see"] += blind
        counts["duration_s"] += dt
        if not any(a <= t < b for a, b in excluded):
            counts["included_s"] += dt
            # Exposure when a face is detected, baseline ready, and UI outside CANNOT_SEE.
            if info["ready"] and eye is not None and not blind:
                counts["ready_s"] += dt
    return counts, events


def main():
    p = common_args(argparse.ArgumentParser(description=__doc__))
    p.add_argument("--input", type=Path, default=COS, help="COS30082 spoof_selfcollected/real")
    p.add_argument("--workers", type=int, default=1, help="Number of independent clips to process in parallel")
    p.add_argument("--turn-threshold", type=float, default=.25, help="Use the final refit from test 3, if available")
    p.add_argument("--review", type=Path, help='JSON keyed by source-relative video path; '
                   '[] = reviewed ordinary footage; [[start,end], ...] excludes deliberate events in seconds')
    p.add_argument("--annotate", action="store_true",
                   help="Review footage in place and save intervals to --review; resume by rerunning")
    args = p.parse_args()
    clips = cos_clips(args.input)
    if args.annotate:
        if not args.review or not clips:
            p.error("--annotate requires --review FILE and a nonempty COS30082 video directory")
        review_clips(clips, args.input, args.review)
        return
    people = sorted({c.person for c in clips})
    if len(people) < 2:
        p.error(f"Need recordings from at least two people for held-out evaluation: {args.input}")
    reviews = json.loads(args.review.read_text(encoding="utf-8")) if args.review else {}
    filenames = {c.path.relative_to(args.input).as_posix() for c in clips}
    if set(reviews) - filenames:
        p.error(f"Unknown reviewed clips: {set(reviews) - filenames}")
    for intervals in reviews.values():
        if any(a < 0 or a >= b or not np.isfinite([a, b]).all() for a, b in intervals):
            p.error("Invalid exclusion interval in --review")

    features = {False: {}, True: {}}
    jobs = [(c, args.backend, args.max_fps, args.width, args.cache) for c in clips]
    with ExitStack() as stack:
        if args.workers < 1:
            p.error("--workers must be >=1")
        mapper = (stack.enter_context(ProcessPoolExecutor(args.workers)).map
                  if args.workers > 1 else map)
        for i, (path, result) in enumerate(mapper(extract, jobs), 1):
            for mode in features:
                features[mode][path] = result[mode]
            print(f"[{i}/{len(clips)}] {path.stem}", flush=True)

    from eye_features import DriverCamera
    totals, details, fold_settings = defaultdict(list), [], {}
    with ExitStack() as stack:
        cameras = {}
        for person in people:
            train = [c for c in clips if c.person != person]
            selected = select_mode(train, features)
            cuts = {mode: threshold(train, features[mode]) for mode in features}
            fold_settings[person] = {"clahe": selected, "brightness_threshold": cuts[selected],
                                     "turn_threshold": args.turn_threshold}
            for clip in (c for c in clips if c.person == person):
                key = clip.path.relative_to(args.input).as_posix()
                for mode in features:
                    cutoff = cuts[mode]
                    if cutoff not in cameras:
                        cameras[cutoff] = stack.enter_context(closing(
                            DriverCamera(backend=args.backend, brightness_threshold=cutoff,
                                         turn_threshold=args.turn_threshold)))
                    counts, alerts = score_clip(cameras[cutoff], features[mode][clip.path], reviews.get(key, []))
                    name = "clahe" if mode else "raw"
                    group = (clip, counts, key in reviews)
                    totals[(name, clip.light)].append(group)
                    if mode == selected:
                        totals[("selected", clip.light)].append(group)
                    details.append(dict(clip=key, person=person, light=clip.light, preprocessing=name,
                                        selected=bool(mode == selected), threshold=cutoff,
                                        reviewed=key in reviews, alerts=alerts, **dict(counts)))
    fitting = select_mode(clips, features)
    config = dict(clahe=fitting, brightness_threshold=threshold(clips, features[fitting]),
                  source="COS30082 live; final fit on all clips after person-held-out evaluation",
                  threshold_rule="minimum 1st percentile of detected face brightness across bright and dim",
                  width=args.width, max_fps=args.max_fps, turn_threshold=args.turn_threshold,
                  person_held_out=fold_settings)
    rows = []
    for (mode, light), group in sorted(totals.items()):
        sums = defaultdict(float)
        checked = 0
        assessed_s = 0.
        for clip, counts, reviewed in group:
            for k, v in counts.items():
                sums[k] += v
            if reviewed:
                checked += 1
                assessed_s += counts["ready_s"]
        cond = f"{mode}/{light}"
        note = f"Leave-one-person-out. Max width {args.width}; " + (
            f"sampled at {args.max_fps} FPS." if args.max_fps else "all source frames.")
        def add(metric, value, unit, a=None, b=None, note_=note):
            rows.append(row(cond, metric, value, unit, a, b, len({c.person for c, _, _ in group}),
                            len(group), note_))
        n, face, blind = int(sums["frames"]), int(sums["face"]), int(sums["cannot_see"])
        add("face_detected", pct(face, n), "%", face, n)
        add("brightness_mean", round(sums["brightness"] / n, 3), "0..255")
        add("cannot_see_state", pct(blind, n), "%", blind, n)
        add("duration", round(sums["duration_s"] / 60, 4), "minutes")
        add("calibrated_visible_exposure", round(sums["ready_s"] / 60, 4), "minutes")
        for event in ("EYES_CLOSED", "LOOK_AWAY"):
            unreviewed = sum(int(counts[event]) for _, counts, rev in group if not rev)
            confirmed = sum(int(counts[event]) for _, counts, rev in group if rev)
            add("unreviewed_" + event.lower(), unreviewed, "alerts",
                note_=f"{len(group)-checked} clips without manual labels.")
            add("false_" + event.lower(), confirmed if not unreviewed else None, "alerts",
                note_=(f"Reviewed {checked}/{len(group)} clips. {unreviewed} unreviewed candidate(s). "
                       f"Reviewed calibrated exposure {assessed_s/60:.3f} min. "
                       "With zero unreviewed alerts the false count is exact."))
    atomic_text(args.results / f"camera_settings_{args.backend}.json", json.dumps(config, indent=2))
    atomic_text(args.results / f"test1_{args.backend}_clips.json", json.dumps(details, indent=2))
    write_results("test1", args.backend, rows, args.results / "camera_results.csv")
    print(f"{len(clips)} clips from {len(people)} people. Final settings {config['clahe']=}, "
          f"{config['brightness_threshold']=}. Results: {args.results}")


if __name__ == "__main__":
    main()
