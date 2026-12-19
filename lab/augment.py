"""Fine-tune the symbol detector on series/shunt diagrams, varied layouts and text clutter."""

import os
import random
import shutil

from PIL import Image, ImageDraw, ImageFont

from .detector import MODEL, ROOT, dataset, symbol


def draw_circuit(seed):
    rng = random.Random(seed)
    paper = Image.new("RGB", (480, 560), (rng.randrange(233, 256),) * 3)
    ink = rng.choice(["#0f2233", "black", "#202020"])
    pen = ImageDraw.Draw(paper)
    x1 = rng.randint(56, 111)
    x2 = rng.randint(325, 400)
    y1 = rng.randint(128, 225)
    y2 = y1 + rng.randint(110, 175)
    width = rng.choice([1, 2, 2, 3])
    L = rng.randint(22, 42)
    labels = []
    font = ImageFont.load_default(size=rng.randint(9, 15))
    pen.text(
        (36, 30),
        rng.choice(["Lab handout", "Exercise 1", "Experiment", "Circuit under test"]),
        font=ImageFont.load_default(size=rng.randint(17, 24)),
        fill=ink,
    )
    for y in (72, 91, 470, 492, 514):
        pen.text(
            (36, y),
            rng.choice(
                [
                    "R1 1k   C1 33n   Measure AC gain   DC bias point",
                    "Calculate the output voltage and phase shift.",
                    "Compare the transient response with your reading.",
                    "",
                    "Study the effect of the circuit components.",
                ]
            ),
            font=font,
            fill=ink,
        )

    def wire(s, t):
        pen.line([s, t], fill=ink, width=width)

    def part(k, x, y, name, rot=False):
        patch = Image.new("RGB", (2 * L + 1, 2 * L + 1), paper.getpixel((0, 0)))
        symbol(ImageDraw.Draw(patch), k, L, L, L, ink, width)
        if rot:
            patch = patch.transpose(Image.Transpose.ROTATE_90)
        paper.paste(patch, (x - L, y - L))
        if rot:
            pen.text((x - L, y - L - 15), name, fill=ink, font=font)
        else:
            pen.text((x + L // 2 + 4, y - 6), name, fill=ink, font=font)
        bw, bh = (1.26 * L, 1.32 * L)
        if k == 0:
            bw, bh = (0.7 * L, 1.28 * L)
        if rot:
            bw, bh = bh, bw
        labels.append(f"{k} {x / 480} {y / 560} {bw / 480} {bh / 560}")

    mid = (x1 + x2) // 2
    yc = (y1 + y2) // 2
    wire((x1, y1), (x2, y1))
    wire((x1, y1), (x1, y2))
    wire((x2, y1), (x2, y2))
    wire((x1, y2), (x2, y2))
    for j in range(3):
        w = 12 - 4 * j
        wire((mid - w, y2 + j * 4), (mid + w, y2 + j * 4))
    pen.text((x1 - 5, y1 - 18), "in", font=font, fill=ink)
    pen.text((x2 + 1, y1 - 18), "out", font=font, fill=ink)
    top = rng.choice([0, 0, 0, 1, 2, 3])
    side = rng.choice([0, 1, 1, 2, 3])
    vals = ["1k", "100n", "1m", "D1N4148"]
    part(4, x1, yc, "V1")
    part(top, mid, y1, "RCLD"[top] + "1 " + vals[top], True)
    part(side, x2, yc, "RCLD"[side] + "2 " + vals[side])
    net = f"V1 in 0 0\n{'RCLD'[top]}1 in out {vals[top]}\n{'RCLD'[side]}2 out 0 {vals[side]}"
    return paper, labels, net


def train():
    os.environ["YOLO_OFFLINE"] = "true"
    os.environ["YOLO_AUTOINSTALL"] = "false"
    from ultralytics import YOLO

    folder = ROOT / "tmp" / "mixed"
    path = dataset(folder, 75)
    for i in range(290):
        im, labels, net = draw_circuit(i + 4710)
        s = "train" if i < 260 else "val"
        im.save(folder / "images" / s / f"aug{i}.png")
        (folder / "labels" / s / f"aug{i}.txt").write_text("\n".join(labels))
        (folder / "netlists" / s / f"aug{i}.cir").write_text(net)
    base = ROOT / "tmp" / "detector" / "run" / "weights" / "best.pt"
    model = YOLO(str(base if base.exists() else MODEL))
    model.train(
        data=str(path),
        epochs=11,
        imgsz=416,
        batch=10,
        device="cpu",
        workers=0,
        plots=False,
        amp=False,
        project=str(folder),
        name="run",
        exist_ok=True,
        cache=True,
        degrees=4,
        scale=0.25,
        fliplr=0.15,
        mosaic=0.15,
        close_mosaic=4,
        optimizer="AdamW",
        lr0=0.001,
        seed=471,
    )
    shutil.copyfile(model.trainer.best, folder / "candidate.pt")


if __name__ == "__main__":
    train()
