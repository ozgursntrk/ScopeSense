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


SINA_ENV = "SCOPESENSE_SINA_MODEL"
SINA_IMGSZ = 960
SINA_NAMES = [
    "Resistor",
    "Capacitor",
    "Inductor",
    "Transistor_BJT",
    "Transistor_MOSFET",
    "Voltage_src",
    "Current_src",
    "GND",
    "Op-Amp",
    "Diode",
]
SINA_CLASSES = {
    "Resistor": "resistor",
    "Capacitor": "capacitor",
    "Inductor": "inductor",
    "Transistor_BJT": "bjt",
    "Transistor_MOSFET": "mosfet",
    "Voltage_src": "voltage",
    "Current_src": "current",
    "GND": "ground",
    "Op-Amp": "opamp",
    "Diode": "diode",
}


def _sina_class(name):
    text = str(name)
    return SINA_CLASSES.get(text, text.lower())


@lru_cache(maxsize=4)
def _sina_torch_model(path):
    from ultralytics import YOLO

    return YOLO(str(path))


def _sina_torch(image_bgr, path):
    model = _sina_torch_model(str(path))
    result = model.predict(
        image_bgr, imgsz=SINA_IMGSZ, conf=0.25, device="cpu", verbose=False
    )[0]
    return [
        {
            "class": _sina_class(model.names[int(box.cls.item())]),
            "box": [float(v) for v in box.xyxyn[0].tolist()],
            "score": round(float(box.conf.item()), 2),
        }
        for box in result.boxes
    ][:50]


def _letterbox(image_bgr, imgsz=SINA_IMGSZ):
    import cv2

    height, width = image_bgr.shape[:2]
    ratio = min(imgsz / height, imgsz / width)
    new_w = max(round(width * ratio), 1)
    new_h = max(round(height * ratio), 1)
    dw, dh = (imgsz - new_w) / 2, (imgsz - new_h) / 2
    top, bottom = round(dh - 0.1), round(dh + 0.1)
    left, right = round(dw - 0.1), round(dw + 0.1)
    resized = cv2.resize(image_bgr, (new_w, new_h), interpolation=cv2.INTER_LINEAR)
    padded = cv2.copyMakeBorder(
        resized, top, bottom, left, right, cv2.BORDER_CONSTANT, value=(114, 114, 114)
    )
    rgb = padded[:, :, ::-1].copy()
    tensor = rgb.transpose(2, 0, 1).astype(np.float32) / 255.0
    return tensor[None, ...], (new_w, new_h, left, top)


def _sina_onnx(image_bgr, path):
    import cv2

    try:
        import onnxruntime as ort

        session = ort.InferenceSession(str(path), providers=["CPUExecutionProvider"])
        input_name = session.get_inputs()[0].name
        tensor, meta = _letterbox(image_bgr)
        raw = session.run(None, {input_name: tensor})[0]
    except ImportError:
        net = cv2.dnn.readNetFromONNX(str(path))
        tensor, meta = _letterbox(image_bgr)
        net.setInput(tensor)
        raw = net.forward()
    array = np.asarray(raw)
    if array.ndim == 3:
        array = array[0]
    channels = 4 + len(SINA_NAMES)
    if array.shape[0] != channels and array.shape[1] == channels:
        array = array.T
    boxes_xywh = array[:4].T
    scores_all = array[4:].T
    classes = scores_all.argmax(axis=1)
    scores = scores_all.max(axis=1)
    keep = scores >= 0.25
    if not np.any(keep):
        return []
    boxes_xywh, classes, scores = boxes_xywh[keep], classes[keep], scores[keep]
    new_w, new_h, left, top = meta
    x, y, w, h = (boxes_xywh[:, i] for i in range(4))
    boxes = np.stack(
        [
            np.clip((x - w / 2 - left) / new_w, 0.0, 1.0),
            np.clip((y - h / 2 - top) / new_h, 0.0, 1.0),
            np.clip((x + w / 2 - left) / new_w, 0.0, 1.0),
            np.clip((y + h / 2 - top) / new_h, 0.0, 1.0),
        ],
        axis=1,
    )
    order = np.argsort(-scores)
    kept = []
    for index in order:
        box = boxes[index]
        duplicate = False
        for other in kept:
            if classes[index] != classes[other]:
                continue
            ix1, iy1 = max(box[0], boxes[other][0]), max(box[1], boxes[other][1])
            ix2, iy2 = min(box[2], boxes[other][2]), min(box[3], boxes[other][3])
            inter = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
            area_a = max(0.0, box[2] - box[0]) * max(0.0, box[3] - box[1])
            area_b = max(0.0, boxes[other][2] - boxes[other][0]) * max(
                0.0, boxes[other][3] - boxes[other][1]
            )
            union = area_a + area_b - inter
            if union > 0 and inter / union > 0.45:
                duplicate = True
                break
        if not duplicate:
            kept.append(index)
    output = []
    for index in kept:
        cls_index = int(classes[index])
        output.append(
            {
                "class": _sina_class(SINA_NAMES[cls_index]),
                "box": [float(v) for v in boxes[index]],
                "score": round(float(scores[index]), 2),
            }
        )
    return output[:50]


def _sina_detect(image, path):
    bgr = np.asarray(image)[:, :, ::-1].copy()
    if Path(path).suffix.lower() == ".onnx":
        return _sina_onnx(bgr, path)
    return _sina_torch(bgr, path)


def _legacy_detect(image):
    if not MODEL.exists():
        return []
    result = detector().predict(
        np.asarray(image)[:, :, ::-1], imgsz=512, conf=0.3, verbose=False
    )[0]
    return [
        {
            "class": NAMES[int(b.cls.item())],
            "box": b.xyxyn[0].tolist(),
            "score": round(float(b.conf.item()), 2),
        }
        for b in result.boxes
    ][:50]


def detect(image):
    """Optional local SINA IC detector with silent fallback to ``symbols.pt``.

    ``SCOPESENSE_SINA_MODEL`` may point to a local SINA ``.pt`` or ``.onnx``
    checkpoint outside the repository.  Missing, unreadable or failing models
    never block the existing detector; if that also fails, return no boxes.
    """
    configured = os.getenv(SINA_ENV)
    if configured and Path(configured).is_file():
        try:
            return _sina_detect(image, configured)
        except Exception:
            pass
    try:
        return _legacy_detect(image)
    except Exception:
        return []


if __name__ == "__main__":
    train()
