"""Experimental symbol detector trained on procedurally generated circuit sheets."""

import os
import random
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
MODEL = ROOT / "lab" / "symbols.pt"
NAMES = ["resistor", "capacitor", "inductor", "diode", "voltage", "npn", "nmos"]


def symbol(draw, k, x, y, L, color, width):
    def line(points):
        draw.line(
            [(x + a * L / 32, y + b * L / 32) for a, b in points],
            fill=color,
            width=width,
        )

    def circle(cx, cy, r):
        draw.ellipse(
            [
                x + (cx - r) * L / 32,
                y + (cy - r) * L / 32,
                x + (cx + r) * L / 32,
                y + (cy + r) * L / 32,
            ],
            outline=color,
            width=width,
        )

    line([(0, -32), (0, -16)])
    line([(0, 16), (0, 32)])
    if k == 0:
        line([(0, -16), (-7, -12), (7, -6), (-7, 0), (7, 6), (-7, 12), (0, 16)])
    elif k == 1:
        for s in (-1, 1):
            line([(0, s * 16), (0, s * 4)])
            line([(-14, s * 4), (14, s * 4)])
    elif k == 2:
        for i in (-12, -4, 4, 12):
            line([(8 * np.sin(a), i - 4 * np.cos(a)) for a in np.linspace(0, np.pi, 12)])
    elif k == 3:
        line([(0, -16), (0, -10), (-12, -10), (0, 10), (12, -10), (0, -10)])
        line([(-12, 10), (12, 10)])
        line([(0, 10), (0, 16)])
    elif k == 4:
        circle(0, 0, 16)
        line([(-5, -6), (5, -6)])
        line([(0, -11), (0, -1)])
        line([(-5, 7), (5, 7)])
    else:
        line([(-10, -13), (-10, 13)])
        line([(-10, 0), (-32, 0)])
        for s in (-1, 1):
            line([(0, s * 16), (-10 if k == 5 else -6, s * 6)])
        if k == 6:
            line([(-6, -13), (-6, 13)])
        else:
            line([(-7, 12), (0, 16), (-2, 9)])
            circle(-6, 0, 18)


def dataset(dest, n=360):
    rng = random.Random(471)
    for i in range(n):
        split = "train" if i < n * 0.9 else "val"
        for directory in ("images", "labels", "netlists"):
            (dest / directory / split).mkdir(parents=True, exist_ok=True)
        pic = Image.new("RGB", (384, 384), (rng.randint(233, 255),) * 3)
        draw = ImageDraw.Draw(pic)
        labels = []
        rows = []
        for j in range(3):
            top = 28 + j * 118
            draw.line(
                [(65, top), (316, top), (316, top + 100), (65, top + 100), (65, top)],
                fill="#333333",
                width=2,
            )
            for column, x in enumerate((65, 190, 316)):
                y = top + 50
                k = 4 if column == 0 else rng.choice([0, 1, 2, 3, 5, 6])
                length = rng.randint(31, 48)
                c = rng.choice(["black", "#222222", "#0b2050"])
                draw.line([(x, top), (x, y - length)], fill=c, width=2)
                draw.line([(x, y + length), (x, top + 100)], fill=c, width=2)
                symbol(draw, k, x, y, length, c, rng.choice([2, 3]))
                name = "RCLDVQM"[k] + str(3 * j + column + 1)
                val = ["1k", "100n", "1m", "D1N4148", "1", "QNPN", "MN"][k]
                draw.text(
                    (x + 22, y - 14),
                    name + "\n" + val,
                    fill=c,
                    font=ImageFont.load_default(size=rng.randint(9, 14)),
                )
                if k >= 5:
                    draw.line(
                        [(x, top + 10), (x - length, top + 10), (x - length, y)],
                        fill=c,
                        width=2,
                    )
                pins = (
                    [f"in{j}"] + ([f"in{j}"] if k >= 5 else []) + ["0"] + (["0"] if k == 6 else [])
                )
                rows.append(" ".join([name, *pins, val]))
                labels.append(
                    f"{k} {x / 384} {y / 384} {1.26 * length / 384} {1.32 * length / 384}"
                )
            draw.text((6, top + 91), "0", fill="black")
        pic.save(dest / "images" / split / f"{i}.png")
        (dest / "labels" / split / f"{i}.txt").write_text("\n".join(labels))
        (dest / "netlists" / split / f"{i}.cir").write_text("\n".join(rows))
    path = dest / "dataset.yaml"
    path.write_text(
        f"path: {dest.as_posix()}\ntrain: images/train\nval: images/val\nnames: {NAMES}\n"
    )
    return path


def train():
    import shutil

    os.environ["YOLO_OFFLINE"] = "true"
    os.environ["YOLO_AUTOINSTALL"] = "false"
    from ultralytics import YOLO

    root = ROOT / "tmp" / "detector"
    data = dataset(root)
    model = YOLO("yolo11n.yaml")
    model.train(
        data=str(data),
        epochs=14,
        imgsz=320,
        batch=12,
        device="cpu",
        workers=0,
        pretrained=False,
        project=str(root),
        name="run",
        exist_ok=True,
        plots=False,
        amp=False,
        cache=True,
        degrees=6,
        fliplr=0.25,
        mosaic=0.3,
        scale=0.2,
        close_mosaic=4,
        seed=471,
    )
    shutil.copyfile(model.trainer.best, MODEL)


@lru_cache(maxsize=1)
def detector():
    from ultralytics import YOLO

    return YOLO(str(MODEL))


def detect(image):
    if not MODEL.exists():
        return []
    result = detector().predict(np.asarray(image)[:, :, ::-1], imgsz=512, conf=0.3, verbose=False)[
        0
    ]
    return [
        {
            "class": NAMES[int(b.cls.item())],
            "box": b.xyxyn[0].tolist(),
            "score": round(float(b.conf.item()), 2),
        }
        for b in result.boxes
    ][:50]


if __name__ == "__main__":
    train()
