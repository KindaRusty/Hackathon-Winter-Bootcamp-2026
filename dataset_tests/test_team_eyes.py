"""Test 3. Evaluate cued, time-labelled actions with participant- or session-held-out splits."""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
import json
from pathlib import Path

from camera_eval import (TEAM, atomic_text, camera_settings, common_args, measurements,
                         pct, row, team_clips, write_results)


ACTIONS = {"eyes_closed": ("EYES_CLOSED", 1.5), "look_away": ("LOOK_AWAY", 2.)}
NORMAL = {"normal", "look_down"}
TURNS = (0.12, 0.18, 0.25, 0.32, 0.40, 0.50)


def folds(clips):
    people = sorted({c.person for c in clips})
    if len(people) >= 2:
        for person in people:
            yield person, [c for c in clips if c.person != person], [c for c in clips if c.person == person]
    elif people:
        sessions = sorted({c.session for c in clips},
                          key=lambda s: (0, int(s)) if s.isdigit() else (1, s))
        if len(sessions) >= 2:
            yield ("session=" + ",".join(sessions[1:]), [c for c in clips if c.session == sessions[0]],
                   [c for c in clips if c.session != sessions[0]])


def score_events(clip, events):
    """One alert of the expected class per action. Wrong and duplicate alerts cannot add hits."""
    counts = Counter()
    used = set()
    for label, a, b in clip.segments:
        if label in ACTIONS:
            event_name, hold = ACTIONS[label]
            counts[label + "_trials"] += 1
            matches = [i for i, (event, t) in enumerate(events)
                       if event == event_name and a + hold - 1e-7 <= t < b]
            if matches:
                counts[label + "_hits"] += 1
                used.add(matches[0])
        elif label in NORMAL:
            counts["normal_s"] += b - a
    for i, (event, t) in enumerate(events):
        if event not in ("LOOK_AWAY", "EYES_CLOSED") or i in used:
            continue
        counts["unmatched"] += 1
        if any(l in NORMAL and a <= t < b for l, a, b in clip.segments):
            counts["false_normal"] += 1
    return counts


def choose(train, scores):
    def quality(cut):
        # Use the bright training trials (the target condition), with all lights as fallback.
        group = [c for c in train if c.light == "bright"] or train
        counts = sum((scores[(c.path, cut)][0] for c in group), Counter())
        recall = [counts[k + "_hits"] / counts[k + "_trials"]
                  for k in ACTIONS if counts[k + "_trials"]]
        return -max(0, counts["false_normal"] - 1), min(recall, default=0), sum(recall), -counts["unmatched"], -abs(cut - 0.25)
    return max(TURNS, key=quality)


def main():
    p = common_args(argparse.ArgumentParser(description=__doc__))
    p.add_argument("--input", type=Path, default=TEAM)
    args = p.parse_args()
    clips = team_clips(args.input)
    splits = list(folds(clips))
    if not splits:
        note = "Need two people or, for one person, two separate sessions. Complete recordings only."
        rows = [row("bright", "recall_" + a, None, "%", notes=note) for a in ACTIONS]
        rows.append(row("all", "false_normal", None, "alerts", notes=note))
        write_results("test3", args.backend, rows, args.results / "camera_results.csv")
        atomic_text(args.results / f"test3_{args.backend}_folds.json",
                    json.dumps({"status": "pending", "complete_clips": len(clips), "reason": note}, indent=2))
        print(f"Pending: {len(clips)} complete clips. {note}")
        return
    from eye_features import DriverCamera
    settings = camera_settings(args.backend, args.results)
    scores = {}
    for i, clip in enumerate(clips, 1):
        values = measurements(clip, args.backend, settings["clahe"], args.max_fps, args.width, args.cache)
        for cut in TURNS:
            with closing(DriverCamera(backend=args.backend, turn_threshold=cut, **settings)) as camera:
                events = []
                for t, eye, turn, brightness in values:
                    _, emitted = camera.update(eye, turn, brightness, t)
                    events.extend(emitted)
            scores[(clip.path, cut)] = score_events(clip, events), events
        print(f"[{i}/{len(clips)}] {clip.person}/{clip.session}/{clip.path.parent.name}", flush=True)
    groups, detail = defaultdict(list), []
    for fold, train, test in splits:
        cut = choose(train, scores)
        for clip in test:
            counts, events = scores[(clip.path, cut)]
            for name in ("all", clip.light, f"{clip.light}/glasses={int(clip.glasses)}"):
                groups[name].append((clip, counts))
            detail.append(dict(fold=fold, turn_threshold=cut, training_clips=len(train),
                               training_people=sorted({c.person for c in train}),
                               training_sessions=sorted({c.session for c in train}),
                               source=clip.path.relative_to(args.input).as_posix(), counts=dict(counts),
                               events=events))
    split_note = "leave-one-person-out" if len({c.person for c in clips}) > 1 else "first session tunes; later sessions test"
    rows = []
    def add(cond, metric, value, unit, a=None, b=None):
        group = groups[cond]
        rows.append(row(cond, metric, value, unit, a, b, len({c.person for c, _ in group}), len(group),
                        f"{split_note}; time labels from the recording cues"))
    for cond, group in list(groups.items()):
        counts = sum((ct for _, ct in group), Counter())
        for a in ACTIONS:
            hits, trials = counts[a + "_hits"], counts[a + "_trials"]
            add(cond, "recall_" + a, pct(hits, trials), "%", hits, trials)
        add(cond, "false_normal", counts["false_normal"], "alerts")
        add(cond, "normal_exposure", round(counts["normal_s"] / 60, 4), "minutes")
        add(cond, "unmatched_alerts", counts["unmatched"], "alerts")
    bright = sum((ct for _, ct in groups.get("bright", [])), Counter())
    if all(bright[a + "_trials"] for a in ACTIONS):
        passed = (all(bright[a + "_hits"] / bright[a + "_trials"] >= .9 for a in ACTIONS)
                  and sum(ct["false_normal"] for _, ct in groups["all"]) <= 1)
        add("all", "meets_test3_target", int(passed), "0/1")
    deployed = choose(clips, scores)
    output = dict(split=split_note, final_turn_threshold=deployed, **settings, held_out=detail)
    atomic_text(args.results / f"test3_{args.backend}_folds.json", json.dumps(output, indent=2))
    write_results("test3", args.backend, rows, args.results / "camera_results.csv")
    print(f"{split_note}; {len(detail)} held-out clips. Final refit turn_threshold={deployed}")


if __name__ == "__main__":
    main()
