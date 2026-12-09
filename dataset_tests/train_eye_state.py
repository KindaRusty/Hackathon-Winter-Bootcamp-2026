"""Train the small network that tells open, closed and covered eyes (dark sunglasses, hand, cloth) apart.

    python dataset_tests/train_eye_state.py extract   # eye crops from the local face images
    python dataset_tests/train_eye_state.py train     # writes models/eye_state.onnx
    python dataset_tests/train_eye_state.py evaluate  # writes results/eye_state.json

Closed eyes come from CEW; one fifth of CEW is kept for measuring. Covered eyes are mostly drawn on real faces. Real sunglasses come from CelebA-Spoof and are listed in
eye_state_labels.json; those of the val and test people are used only to measure.
Run with the .driveguard environment (PyTorch, OpenCV, ONNX Runtime, and onnx for the export). Images stay where they are.
"""
import argparse
import json
import multiprocessing
import os
import zlib
from pathlib import Path

import cv2
import numpy as np

from eye_state import HEIGHT, WIDTH, eye_crop
from onnx_landmarks import OnnxLandmarks

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
CACHE = REPO / ".driveguard" / "eye-cover"
LABELS = HERE / "eye_state_labels.json"
COS = Path(r"D:\A Fall Semester 2026\COS30082-Applied Machine Learning"
           r"\Project Facial Recognition with Emotion and Liveness"
           r"\Project Facial Recognition with Emotion and Liveness\data\processed")
HELD_OUT_PERSON = "NTK"  # Kiên: never used for training, so the team clips stay a fair test
MIN_LIGHT = 40


def read(path):
    return cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR)


def sources(cos):
    """name -> image paths. The group decides where the images are used."""
    cew = REPO / "datasets" / "cew"
    people = sorted((cos / "spoof_self" / "real").rglob("*.jpg"))
    return {
        "celeba_train": sorted((cos / "spoof_celeba" / "train" / "live").glob("*.jpg")),
        "celeba_val": sorted((cos / "spoof_celeba" / "val" / "live").glob("*.jpg")),
        "celeba_test": sorted((cos / "spoof_celeba" / "test" / "live").glob("*.jpg")),
        "team_train": [p for p in people if HELD_OUT_PERSON not in p.name],
        "team_test": [p for p in people if HELD_OUT_PERSON in p.name],
        "cew_closed": sorted((cew / "dataset_B_FacialImages" / "ClosedFace").glob("*.*")),
        "cew_open": sorted((cew / "dataset_B_FacialImages" / "OpenFace").glob("*.*")),
    }


def extract(cos):
    CACHE.mkdir(parents=True, exist_ok=True)
    finder = OnnxLandmarks(static_image_mode=True)
    for name, paths in sources(cos).items():
        crops, kept = [], []
        for path in paths:
            image = read(path)
            if image is None:
                continue
            scale = 256 / max(image.shape[:2])
            if scale > 1:
                image = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
            xy = finder.detect(image)
            crop = None if xy is None else eye_crop(image, xy)
            if crop is not None:
                crops.append(crop)
                kept.append(path.name)
        np.savez(CACHE / f"{name}.npz", crops=np.array(crops, np.uint8), names=np.array(kept))
        print(f"{name}: face found in {len(kept)}/{len(paths)}", flush=True)


# Drawing ---------------------------------------------------------------------------------------

def _lens(shape, center, w, h, rng):
    """Mask (0..1) of one lens, drawn four times larger and reduced so that edges are smooth."""
    big = np.zeros((shape[0] * 4, shape[1] * 4), np.uint8)
    cx, cy, w, h = center[0] * 4, center[1] * 4, w * 4, h * 4
    kind = rng.integers(3)
    if kind == 0:
        cv2.ellipse(big, (int(cx), int(cy)), (int(w / 2), int(h / 2)), 0, 0, 360, 255, -1)
    else:
        top, bottom = (w / 2, w / 2) if kind == 1 else (w / 2, w / 2.9)
        poly = np.array([[cx - top, cy - h / 2], [cx + top, cy - h / 2],
                         [cx + bottom, cy + h / 2], [cx - bottom, cy + h / 2]], np.int32)
        cv2.fillPoly(big, [poly], 255)
        blur = int(h / 4) | 1
        big = np.where(cv2.GaussianBlur(big, (blur, blur), 0) > 127, 255, 0).astype(np.uint8)
    return cv2.resize(big, shape[::-1], interpolation=cv2.INTER_AREA)[..., None] / 255


def draw_glasses(crop, rng, dark):
    """Sunglasses (dark) or ordinary glasses with clear lenses."""
    out = crop.astype(np.float32)
    s = WIDTH / 1.5  # Pixels between the outer eye corners, see eye_crop
    middle, drop = WIDTH / 2 + rng.normal(0, 1), HEIGHT / 2 + rng.uniform(-1, 3)
    gap, w, h = s * rng.uniform(.30, .37), s * rng.uniform(.50, .66), s * rng.uniform(.30, .52)
    frame = rng.uniform(0, 70, 3)
    tint = rng.uniform(0, 55) + rng.normal(0, 8, 3)
    strength = rng.uniform(.82, 1) if dark else rng.uniform(0, .18)
    fade = rng.uniform(0, .25) if dark else 0
    lens_rng = np.random.default_rng(rng.integers(1 << 30))
    lens_state = lens_rng.bit_generator.state
    for side in (-1, 1):
        lens_rng.bit_generator.state = lens_state  # Both lenses have the same shape
        center = (middle + side * gap, drop)
        outer = _lens(crop.shape[:2], center, w + 2.5, h + 2.5, lens_rng)
        lens_rng.bit_generator.state = lens_state
        inner = _lens(crop.shape[:2], center, w, h, lens_rng)
        rim = np.clip(outer - inner, 0, 1)
        rows = np.linspace(0, 1, crop.shape[0])[:, None, None]
        alpha = inner * np.clip(strength - fade * rows, 0, 1)
        out = out * (1 - alpha) + np.clip(tint, 0, 90) * alpha
        if rng.random() < .5:  # Reflection
            spot = np.zeros(crop.shape[:2], np.float32)
            at = (int(center[0] + rng.uniform(-w / 3, w / 3)), int(center[1] + rng.uniform(-h / 3, h / 4)))
            cv2.ellipse(spot, at, (int(rng.integers(1, 8)), int(rng.integers(1, 4))), float(rng.uniform(0, 90)), 0, 360, 1, -1)
            spot = cv2.GaussianBlur(spot, (0, 0), 1.2)[..., None] * inner * rng.uniform(.1, .75 if dark else .5)
            out = out * (1 - spot) + rng.uniform(140, 255) * spot
        out = out * (1 - rim) + frame * rim
    bridge = np.zeros(crop.shape[:2], np.float32)
    y = int(drop - h / 6)
    cv2.line(bridge, (int(middle - gap + w / 2), y), (int(middle + gap - w / 2), y), 1, int(rng.integers(1, 3)))
    return np.clip(out * (1 - bridge[..., None]) + frame * bridge[..., None], 0, 255).astype(np.uint8)


def draw_cover(crop, rng):
    """A hand, cloth or visor across both eyes."""
    out = crop.copy()
    top, bottom = int(rng.integers(0, 9)), int(rng.integers(23, HEIGHT + 1))
    base = crop[rng.integers(HEIGHT - 6, HEIGHT), rng.integers(8, WIDTH - 8)] if rng.random() < .5 else rng.uniform(0, 230, 3)
    texture = cv2.GaussianBlur(rng.normal(0, 30, (bottom - top, WIDTH, 1)).astype(np.float32), (0, 0), rng.uniform(1, 5))
    out[top:bottom] = np.clip(base + texture.reshape(bottom - top, WIDTH, 1) * 3, 0, 255)
    return out


def augment(crop, rng):
    """Light, colour, focus, JPEG and small alignment errors."""
    m = cv2.getRotationMatrix2D((WIDTH / 2, HEIGHT / 2), rng.normal(0, 4), rng.uniform(.88, 1.15))
    m[:, 2] += rng.normal(0, 1.5, 2)
    out = cv2.warpAffine(crop, m, (WIDTH, HEIGHT), borderMode=cv2.BORDER_REPLICATE)
    if rng.random() < .5:
        out = out[:, ::-1]
    if rng.random() < .5:
        out = cv2.GaussianBlur(out, (0, 0), rng.uniform(.3, 1.6))
    x = 255 * (out.astype(np.float32) / 255) ** rng.uniform(.6, 1.7)
    x = x * rng.uniform(.35, 1.25) + rng.normal(0, 5, 3)
    x = x + rng.normal(0, rng.uniform(0, 9), x.shape)
    out = np.clip(x, 0, 255).astype(np.uint8)
    if rng.random() < .4:
        out = cv2.imdecode(cv2.imencode(".jpg", out, [cv2.IMWRITE_JPEG_QUALITY, int(rng.integers(35, 95))])[1], 1)
    return out


def sample(pools, n, rng):
    """pools: crops with open, closed and really covered eyes. Glasses with clear lenses appear on open and closed eyes."""
    x, y = np.empty((n, HEIGHT, WIDTH, 3), np.uint8), np.empty(n, np.int64)
    for i in range(n):
        y[i] = rng.choice(3, p=(.36, .32, .32))
        source = pools[y[i]] if y[i] < 2 else pools[0] if rng.random() < .6 else pools[1]
        crop = source[rng.integers(len(source))]
        kind = rng.random()
        if y[i] < 2:
            crop = draw_glasses(crop, rng, dark=False) if kind < .3 else crop
        elif kind < .25:
            crop = pools[2][rng.integers(len(pools[2]))]
        else:
            crop = draw_cover(crop, rng) if kind < .4 else draw_glasses(crop, rng, dark=True)
        x[i] = augment(crop, rng)
    return x, y


def _start_worker(*pools):
    global _pools
    cv2.setNumThreads(1)
    _pools = pools


def _work(job):
    n, seed = job
    return sample(_pools, n, np.random.default_rng(seed))


# Training --------------------------------------------------------------------------------------

def load(name):
    with np.load(CACHE / f"{name}.npz") as data:
        return data["crops"], data["names"]


def split(name, labels):
    """(visible crops, really covered crops). Images marked 'skip' are unclear and not used."""
    crops, names = load(name)
    covered = np.isin(names, labels.get("covered", []))
    skip = np.isin(names, labels.get("skip", []))
    if name.endswith("_train"):
        # In the dark nobody can see the eyes either; DriverCamera reports low light for those frames
        skip |= crops.reshape(len(crops), -1).mean(axis=1) < MIN_LIGHT
    return crops[~covered & ~skip], crops[covered]


def cew(name, labels, test):
    """One fifth of the CEW people, chosen by file name, is only for measuring."""
    crops, names = load(name)
    held_out = np.array([zlib.crc32(str(n).encode()) % 5 == 0 for n in names])
    bad = np.isin(names, labels["covered"] + labels["skip"])
    return crops[~bad & (held_out == test)]


def train(epochs, seed):
    import torch
    from torch import nn

    torch.manual_seed(seed)
    rng = np.random.default_rng(seed)
    labels = json.loads(LABELS.read_text(encoding="utf-8"))
    web, covered = split("celeba_train", labels)
    team, _ = split("team_train", labels)
    closed, opened = cew("cew_closed", labels, False), cew("cew_open", labels, False)

    def block(a, b, stride):
        return nn.Sequential(nn.Conv2d(a, b, 3, stride, 1, bias=False), nn.BatchNorm2d(b), nn.ReLU())

    device = "cuda" if torch.cuda.is_available() else "cpu"
    build = lambda: nn.Sequential(block(3, 12, 2), block(12, 24, 2), block(24, 32, 1), block(32, 48, 2),
                                  nn.AdaptiveAvgPool2d(1), nn.Flatten(), nn.Dropout(.2), nn.Linear(48, 3))
    to_input = lambda x: torch.from_numpy(x.astype(np.float32).transpose(0, 3, 1, 2) / 255).to(device)

    def fit(pools, epochs):
        torch.manual_seed(seed)
        net = build().to(device)
        steps, batch = 150, 128
        opt = torch.optim.AdamW(net.parameters(), 2e-3, weight_decay=1e-3)
        schedule = torch.optim.lr_scheduler.OneCycleLR(opt, 4e-3, epochs * steps)
        workers = multiprocessing.Pool(max(1, (os.cpu_count() or 4) - 4), _start_worker, pools)
        for epoch in range(epochs):
            net.train()
            total = 0
            # Drawing is the slow part, so several processes do it
            for x, y in workers.imap_unordered(_work, [(batch, int(rng.integers(1 << 40))) for _ in range(steps)]):
                loss = nn.functional.cross_entropy(net(to_input(x)), torch.from_numpy(y).to(device), label_smoothing=.02)
                opt.zero_grad()
                loss.backward()
                opt.step()
                schedule.step()
                total += loss.item()
            print(f"epoch {epoch + 1}/{epochs} loss {total / steps:.4f}", flush=True)
        workers.terminate()
        return net.eval()

    # CelebA and the team videos have no open/closed label and contain blinks. A first network, taught open eyes
    # from CEW, removes the ones it takes for closed or covered
    first = fit((np.concatenate([opened, opened]), closed, covered), max(4, epochs // 3))
    with torch.no_grad():
        clean = lambda crops: crops[torch.cat([first(to_input(part)).argmax(1) for part in np.array_split(crops, 50)]).cpu().numpy() == 0]
        web_open, team_open = clean(web), clean(team)
    print(f"open eyes kept: CelebA {len(web_open)}/{len(web)}, team {len(team_open)}/{len(team)}", flush=True)
    net = fit((np.concatenate([web_open] + [team_open] * 2 + [opened] * 4), closed, covered), epochs)
    model = nn.Sequential(net, nn.Softmax(1)).cpu().eval()
    path = HERE / "models" / "eye_state.onnx"
    torch.onnx.export(model, torch.zeros(1, 3, HEIGHT, WIDTH), str(path), input_names=["crop"],
                      output_names=["state"], opset_version=13, dynamic_axes={"crop": {0: "n"}, "state": {0: "n"}})
    print(path, path.stat().st_size, "bytes")


def evaluate():
    from eye_state import EyeState

    labels = json.loads(LABELS.read_text(encoding="utf-8"))
    model = EyeState()
    parts = [split(name, labels) for name in ("celeba_val", "celeba_test")]
    groups = {"CEW open eyes, people not in training": (cew("cew_open", labels, True), 0),
              "CEW closed eyes, people not in training": (cew("cew_closed", labels, True), 1),
              "Real sunglasses (CelebA-Spoof), people not in training": (np.concatenate([p[1] for p in parts]), 2),
              "CelebA-Spoof eyes without sunglasses, people not in training (some are closed)": (np.concatenate([p[0] for p in parts]), None),
              "Kien, COS30082 clips, not in training (some are blinks)": (split("team_test", labels)[0], None)}
    report = {}
    for name, (crops, truth) in groups.items():
        counts = np.bincount(model.probability(crops).argmax(1), minlength=3)
        report[name] = dict(images=len(crops), judged_open=int(counts[0]), judged_closed=int(counts[1]), judged_covered=int(counts[2]))
        if truth is not None:
            report[name]["correct_pct"] = round(100 * counts[truth] / len(crops), 1)
        print(name, report[name])
    closed, opened = (model.probability(groups[k][0])[:, 1] for k in list(groups)[1::-1])
    report["AUC closed against open, CEW people not in training"] = round(float(
        ((closed[:, None] > opened).mean() + (closed[:, None] == opened).mean() / 2)), 4)
    report["note"] = ("Single images. Sunglasses were picked out by eye among the highest scores of earlier versions of the "
                      "model, so some hard ones may be missing and their recall may be too high.")
    print("AUC", report["AUC closed against open, CEW people not in training"])
    (REPO / "results" / "eye_state.json").write_text(json.dumps(report, indent=2), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("stage", choices=["extract", "train", "evaluate"])
    parser.add_argument("--cos", type=Path, default=COS, help="data/processed folder of the COS30082 project")
    parser.add_argument("--epochs", type=int, default=20)
    parser.add_argument("--seed", type=int, default=0)
    args = parser.parse_args()
    if args.stage == "extract":
        extract(args.cos)
    elif args.stage == "train":
        train(args.epochs, args.seed)
    else:
        evaluate()


if __name__ == "__main__":
    main()
