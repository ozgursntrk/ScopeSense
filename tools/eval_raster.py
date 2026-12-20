"""Offline raster component-detector evaluation for SINA IC and baselines.

Runs the local SINA IC model (PyTorch and ONNX) on figure crops from raster PDF
pages, checks raw-output and detection parity between the two runtimes, and
scores class/location accuracy against manually transcribed boxes in
``docs/raster_reference/annotations.json``.  No cloud or local vision API is
used and no model weights are copied or written to the repository.

Typical use from the project root (with ONNX Runtime available in the chosen
Python environment):

    python -m tools.eval_raster --annotations docs/raster_reference/annotations.json
"""

import argparse
import json
import os
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ANNOTATIONS = ROOT / "docs/raster_reference/annotations.json"
DEFAULT_OUT = ROOT / "tmp/raster_eval"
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
BASELINE_MAP = {
    "resistor": "Resistor",
    "capacitor": "Capacitor",
    "inductor": "Inductor",
    "diode": "Diode",
    "voltage": "Voltage_src",
    "npn": "Transistor_BJT",
    "nmos": "Transistor_MOSFET",
}


def default_pdf_root():
    env = os.getenv("SCOPESENSE_EVAL_PDF_ROOT") or os.getenv("SCOPESENSE_PDF_ROOT")
    if env:
        return Path(env)
    cached = Path.home() / "OneDrive" / "Belgeler" / "ChatGPT" / "EE471" / "tmp"
    if cached.is_dir():
        return cached
    return ROOT / "examples"


def default_model_root():
    env = os.getenv("SCOPESENSE_SINA_ROOT")
    if env:
        return Path(env)
    return Path.home() / "OneDrive" / "Belgeler" / "ChatGPT" / "EE471" / "tmp"


def load_annotations(path=DEFAULT_ANNOTATIONS):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return data.get("cases", data) if isinstance(data, dict) else data


def render_crops(cases, pdf_root, out_dir):
    import pypdfium2 as pdfium

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    crops = {}
    for case in cases:
        pdf_path = Path(case["pdf"])
        if not pdf_path.is_absolute():
            pdf_path = Path(pdf_root) / pdf_path
        if not pdf_path.exists():
            print(f"skip {case['id']}: PDF not found at {pdf_path}", file=sys.stderr)
            continue
        scale = float(case.get("render_scale", 2))
        with pdfium.PdfDocument(pdf_path.read_bytes()) as document:
            page = document[int(case.get("page", 1)) - 1]
            image = page.render(scale=scale).to_pil().convert("RGB")
        width, height = image.size
        x0, y0, x1, y1 = case["crop"]
        crop = image.crop(
            (round(x0 * width), round(y0 * height), round(x1 * width), round(y1 * height))
        )
        target = out_dir / f"{case['id']}.png"
        crop.save(target)
        crops[case["id"]] = target
    return crops


def letterbox_input(image_bgr, imgsz=960):
    """Match Ultralytics LetterBox(center=True, auto=False, stride=32)."""
    import cv2

    height, width = image_bgr.shape[:2]
    r = min(imgsz / height, imgsz / width)
    new_w = max(round(width * r), 1)
    new_h = max(round(height * r), 1)
    dw = (imgsz - new_w) / 2
    dh = (imgsz - new_h) / 2
    top = round(dh - 0.1)
    bottom = round(dh + 0.1)
    left = round(dw - 0.1)
    right = round(dw + 0.1)
    resized = cv2.resize(image_bgr, (new_w, new_h), interpolation=cv2.INTER_LINEAR)
    padded = cv2.copyMakeBorder(
        resized, top, bottom, left, right, cv2.BORDER_CONSTANT, value=(114, 114, 114)
    )
    rgb = padded[:, :, ::-1].copy()
    tensor = rgb.transpose(2, 0, 1).astype(np.float32) / 255.0
    meta = {
        "imgsz": imgsz,
        "new_w": new_w,
        "new_h": new_h,
        "left": left,
        "top": top,
        "orig_w": width,
        "orig_h": height,
    }
    return tensor[None, ...], meta


def nms_classwise(boxes, scores, classes, iou_threshold=0.45):
    order = np.argsort(-scores)
    kept = []
    for index in order:
        box = boxes[index]
        if any(
            classes[index] == classes[other]
            and box_iou(box, boxes[other]) > iou_threshold
            for other in kept
        ):
            continue
        kept.append(int(index))
    return kept


def decode_raw(raw, names, meta, *, conf=0.25, iou=0.45):
    """Decode Ultralytics YOLOv8 ``[1, 4+nc, N]`` output to normalized boxes."""
    array = np.asarray(raw)
    if array.ndim == 3:
        array = array[0]
    channels = 4 + len(names)
    if array.shape[0] != channels and array.shape[1] == channels:
        array = array.T
    boxes_xywh = array[:4].T
    class_scores = array[4:].T
    classes = class_scores.argmax(axis=1)
    scores = class_scores.max(axis=1)
    keep = scores >= conf
    if not np.any(keep):
        return []
    boxes_xywh = boxes_xywh[keep]
    classes = classes[keep]
    scores = scores[keep]
    x = boxes_xywh[:, 0]
    y = boxes_xywh[:, 1]
    w = boxes_xywh[:, 2]
    h = boxes_xywh[:, 3]
    new_w, new_h = float(meta["new_w"]), float(meta["new_h"])
    left, top = float(meta["left"]), float(meta["top"])
    x1 = np.clip((x - w / 2 - left) / new_w, 0.0, 1.0)
    y1 = np.clip((y - h / 2 - top) / new_h, 0.0, 1.0)
    x2 = np.clip((x + w / 2 - left) / new_w, 0.0, 1.0)
    y2 = np.clip((y + h / 2 - top) / new_h, 0.0, 1.0)
    boxes = np.stack([x1, y1, x2, y2], axis=1)
    valid = (boxes[:, 2] > boxes[:, 0]) & (boxes[:, 3] > boxes[:, 1])
    if not np.all(valid):
        boxes, scores, classes = boxes[valid], scores[valid], classes[valid]
    kept = nms_classwise(boxes, scores, classes, iou)
    detections = []
    for index in kept:
        cls_index = int(classes[index])
        detections.append(
            {
                "class": names[cls_index] if cls_index < len(names) else str(cls_index),
                "score": round(float(scores[index]), 4),
                "box": [round(float(v), 5) for v in boxes[index]],
            }
        )
    return sorted(detections, key=lambda item: -item["score"])


def raw_stats(torch_raw, onnx_raw):
    a = np.asarray(torch_raw, dtype=np.float64)
    b = np.asarray(onnx_raw, dtype=np.float64)
    if a.shape != b.shape:
        return {
            "same_shape": False,
            "torch_shape": list(a.shape),
            "onnx_shape": list(b.shape),
            "max_abs_diff": None,
            "mean_abs_diff": None,
            "p99_abs_diff": None,
            "cosine": None,
        }
    diff = np.abs(a - b)
    norm_a = float(np.linalg.norm(a.ravel()))
    norm_b = float(np.linalg.norm(b.ravel()))
    cosine = (
        float(np.dot(a.ravel(), b.ravel()) / (norm_a * norm_b))
        if norm_a and norm_b
        else None
    )
    return {
        "same_shape": True,
        "shape": list(a.shape),
        "max_abs_diff": round(float(diff.max()), 6),
        "mean_abs_diff": round(float(diff.mean()), 8),
        "p99_abs_diff": round(float(np.percentile(diff, 99)), 6),
        "cosine": round(cosine, 8) if cosine is not None else None,
    }


def box_iou(a, b):
    x1 = max(float(a[0]), float(b[0]))
    y1 = max(float(a[1]), float(b[1]))
    x2 = min(float(a[2]), float(b[2]))
    y2 = min(float(a[3]), float(b[3]))
    intersection = max(0.0, x2 - x1) * max(0.0, y2 - y1)
    area_a = max(0.0, float(a[2]) - float(a[0])) * max(0.0, float(a[3]) - float(a[1]))
    area_b = max(0.0, float(b[2]) - float(b[0])) * max(0.0, float(b[3]) - float(b[1]))
    union = area_a + area_b - intersection
    return intersection / union if union > 0 else 0.0


def match_detections(reference, candidate, iou_threshold=0.5):
    """Greedy confidence-ordered matching of same-class detections."""
    used = set()
    matches = []
    remaining = []
    for pred in sorted(candidate, key=lambda item: -float(item.get("score", 0))):
        best = None
        for index, truth in enumerate(reference):
            if index in used or truth["class"] != pred["class"]:
                continue
            overlap = box_iou(truth["box"], pred["box"])
            if overlap >= iou_threshold and (best is None or overlap > best[0]):
                best = (overlap, index)
        if best is None:
            remaining.append(pred)
        else:
            used.add(best[1])
            matches.append((best[1], pred, best[0]))
    missing = [truth for index, truth in enumerate(reference) if index not in used]
    return matches, remaining, missing


def evaluate_predictions(cases, predictions, *, iou_threshold=0.5):
    """Return micro/macro class+location metrics plus per-case and per-class rows."""
    per_case = []
    tp = fp = fn = 0
    matched_ious = []
    per_class = {}
    all_cases = {case["id"]: case for case in cases}
    for case_id, predictions_for_case in predictions.items():
        case = all_cases.get(case_id, {"annotations": []})
        truth = case.get("annotations", [])
        matches, extra, missing = match_detections(
            truth, predictions_for_case, iou_threshold
        )
        case_tp, case_fp, case_fn = len(matches), len(extra), len(missing)
        tp += case_tp
        fp += case_fp
        fn += case_fn
        matched_ious.extend(match[2] for match in matches)
        per_case.append(
            {
                "case": case_id,
                "ground_truth": len(truth),
                "predictions": len(predictions_for_case),
                "tp": case_tp,
                "fp": case_fp,
                "fn": case_fn,
                "precision": round(case_tp / len(predictions_for_case), 4)
                if predictions_for_case
                else 0.0,
                "recall": round(case_tp / len(truth), 4) if truth else 0.0,
                "mean_iou": round(
                    float(np.mean([match[2] for match in matches])), 4
                )
                if matches
                else 0.0,
            }
        )
        for class_name in {item["class"] for item in truth} | {
            item["class"] for item in predictions_for_case
        }:
            stats = per_class.setdefault(
                class_name,
                {"gt": 0, "predictions": 0, "tp": 0, "fp": 0, "fn": 0},
            )
            class_truth = [item for item in truth if item["class"] == class_name]
            class_pred = [
                item for item in predictions_for_case if item["class"] == class_name
            ]
            class_matches, class_extra, class_missing = match_detections(
                class_truth, class_pred, iou_threshold
            )
            stats["gt"] += len(class_truth)
            stats["predictions"] += len(class_pred)
            stats["tp"] += len(class_matches)
            stats["fp"] += len(class_extra)
            stats["fn"] += len(class_missing)
    for stats in per_class.values():
        stats["precision"] = (
            round(stats["tp"] / stats["predictions"], 4) if stats["predictions"] else 0.0
        )
        stats["recall"] = round(stats["tp"] / stats["gt"], 4) if stats["gt"] else 0.0

    aps = {}
    for class_name in sorted(per_class):
        rows = []
        for case_id, predictions_for_case in predictions.items():
            truth = [
                item
                for item in all_cases.get(case_id, {}).get("annotations", [])
                if item["class"] == class_name
            ]
            for pred in predictions_for_case:
                if pred["class"] == class_name:
                    rows.append((float(pred.get("score", 0)), case_id, pred, truth))
        if not rows:
            continue
        rows.sort(key=lambda item: -item[0])
        used = {}
        tp_running = fp_running = 0
        precisions, recalls = [], []
        gt_total = sum(len(truth) for truth in [
            [item for item in case.get("annotations", []) if item["class"] == class_name]
            for case in cases
        ])
        for _, case_id, pred, truth in rows:
            used_ids = used.setdefault(case_id, set())
            best_index, best_iou = None, 0.0
            for index, item in enumerate(truth):
                if index in used_ids:
                    continue
                overlap = box_iou(item["box"], pred["box"])
                if overlap >= iou_threshold and overlap > best_iou:
                    best_index, best_iou = index, overlap
            if best_index is None:
                fp_running += 1
            else:
                used_ids.add(best_index)
                tp_running += 1
            precisions.append(tp_running / (tp_running + fp_running))
            recalls.append(tp_running / gt_total if gt_total else 0.0)
        ap = 0.0
        previous_recall = 0.0
        for recall_value, precision_value in zip(recalls, precisions, strict=True):
            ap += (recall_value - previous_recall) * precision_value
            previous_recall = recall_value
        aps[class_name] = round(ap, 4)

    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    map50 = float(np.mean(list(aps.values()))) if aps else 0.0
    return {
        "iou_threshold": iou_threshold,
        "ground_truth": tp + fn,
        "predictions": tp + fp,
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "mean_iou": round(float(np.mean(matched_ious)), 4) if matched_ious else 0.0,
        "map50": round(map50, 4),
        "ap50": aps,
        "per_class": dict(sorted(per_class.items())),
        "per_case": per_case,
    }


def detection_parity(torch_detections, onnx_detections, *, iou_threshold=0.95):
    matches, extra, missing = match_detections(
        [
            {**item, "box": item["box"]}
            for item in torch_detections
        ],
        onnx_detections,
        iou_threshold,
    )
    score_diffs = [
        abs(float(torch_detections[index]["score"]) - float(pred["score"]))
        for index, pred, _ in matches
    ]
    return {
        "torch_detections": len(torch_detections),
        "onnx_detections": len(onnx_detections),
        "matched": len(matches),
        "matched_fraction": round(len(matches) / len(torch_detections), 4)
        if torch_detections
        else 1.0,
        "unmatched_torch": len(missing),
        "unmatched_onnx": len(extra),
        "max_score_diff": round(max(score_diffs), 6) if score_diffs else 0.0,
        "mean_iou": round(float(np.mean([m[2] for m in matches])), 6) if matches else 0.0,
    }


def _run_torch_raw(model_path, tensor):
    import torch
    from ultralytics import YOLO

    model = YOLO(str(model_path))
    model.model.eval()
    with torch.inference_mode():
        output = model.model(torch.from_numpy(tensor))
    raw = output[0] if isinstance(output, (tuple, list)) else output
    return raw.detach().cpu().numpy(), model


def _run_onnx_raw(model_path, tensor):
    try:
        import onnxruntime as ort

        session = ort.InferenceSession(str(model_path), providers=["CPUExecutionProvider"])
        input_name = session.get_inputs()[0].name
        return session.run(None, {input_name: tensor})[0]
    except ImportError:
        import cv2

        net = cv2.dnn.readNetFromONNX(str(model_path))
        net.setInput(tensor)
        return net.forward()


def _run_baseline(model_path, crops, *, conf, names_map):
    from ultralytics import YOLO

    model = YOLO(str(model_path))
    detections = {}
    for case_id, crop_path in crops.items():
        import cv2

        image = cv2.imread(str(crop_path))
        result = model.predict(image, imgsz=512, conf=conf, device="cpu", verbose=False)[0]
        items = []
        for box in result.boxes:
            raw_name = model.names[int(box.cls.item())]
            mapped = names_map.get(str(raw_name), str(raw_name))
            items.append(
                {
                    "class": mapped,
                    "score": round(float(box.conf.item()), 4),
                    "box": [round(float(v), 5) for v in box.xyxyn[0].tolist()],
                }
            )
        detections[case_id] = items
    return detections


def run(annotations_path, pdf_root, out_dir, *, torch_model, onnx_model, baseline_model,
        conf=0.25, iou=0.45):
    import cv2

    cases = load_annotations(annotations_path)
    out_dir = Path(out_dir)
    crops = render_crops(cases, pdf_root, out_dir / "crops")
    evaluated_cases = [case for case in cases if case["id"] in crops]
    predictions_torch = {}
    predictions_onnx = {}
    predictions_baseline = {}
    parity = {}
    parity_per_case = {}
    results = {
        "annotations": str(Path(annotations_path)),
        "conf_threshold": conf,
        "nms_iou": iou,
        "models": {
            "torch": str(torch_model),
            "onnx": str(onnx_model),
            "baseline": str(baseline_model) if baseline_model else None,
        },
        "crops": {key: str(value) for key, value in crops.items()},
    }

    torch_model = Path(torch_model)
    onnx_model = Path(onnx_model)
    have_torch = torch_model.exists()
    have_onnx = onnx_model.exists()

    for case in evaluated_cases:
        image = cv2.imread(str(crops[case["id"]]))
        tensor, meta = letterbox_input(image, 960)
        torch_detections = onnx_detections = None
        torch_raw = onnx_raw = None
        if have_torch:
            torch_raw, _ = _run_torch_raw(torch_model, tensor)
            torch_detections = decode_raw(torch_raw, SINA_NAMES, meta, conf=conf, iou=iou)
            predictions_torch[case["id"]] = torch_detections
        if have_onnx:
            try:
                onnx_raw = _run_onnx_raw(onnx_model, tensor)
                onnx_detections = decode_raw(onnx_raw, SINA_NAMES, meta, conf=conf, iou=iou)
                predictions_onnx[case["id"]] = onnx_detections
            except Exception as exc:
                results.setdefault("warnings", []).append(
                    f"ONNX inference failed for {case['id']}: {type(exc).__name__}: {exc}"
                )
        if torch_raw is not None and onnx_raw is not None:
            parity_per_case[case["id"]] = raw_stats(torch_raw, onnx_raw)
            if torch_detections is not None and onnx_detections is not None:
                parity_per_case[case["id"]]["detections"] = detection_parity(
                    torch_detections, onnx_detections
                )

    if parity_per_case:
        shape_ok = all(item.get("same_shape") for item in parity_per_case.values())
        parity = {
            "cases": len(parity_per_case),
            "same_shape_all": shape_ok,
            "max_abs_diff": max(
                (item.get("max_abs_diff") or 0.0) for item in parity_per_case.values()
            ),
            "mean_abs_diff": round(
                float(
                    np.mean(
                        [item.get("mean_abs_diff") or 0.0 for item in parity_per_case.values()]
                    )
                ),
                8,
            ),
            "min_cosine": min(
                item.get("cosine") or 0.0 for item in parity_per_case.values()
            ),
            "per_case": parity_per_case,
        }
        results["parity"] = parity

    accuracy = {}
    if predictions_torch:
        accuracy["sina_torch"] = evaluate_predictions(
            evaluated_cases, predictions_torch, iou_threshold=0.5
        )
    if predictions_onnx:
        accuracy["sina_onnx"] = evaluate_predictions(
            evaluated_cases, predictions_onnx, iou_threshold=0.5
        )
    if baseline_model and Path(baseline_model).exists():
        predictions_baseline = _run_baseline(
            baseline_model, crops, conf=conf, names_map=BASELINE_MAP
        )
        accuracy["baseline"] = evaluate_predictions(
            evaluated_cases, predictions_baseline, iou_threshold=0.5
        )
    results["accuracy"] = accuracy
    results["predictions"] = {
        "sina_torch": predictions_torch,
        "sina_onnx": predictions_onnx,
        "baseline": predictions_baseline,
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(
        json.dumps(results, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return results


def _print_summary(results):
    print("SINA IC raster evaluation")
    if "parity" in results:
        parity = results["parity"]
        print(
            f"PyTorch vs ONNX raw parity: same_shape={parity['same_shape_all']}, "
            f"max_abs={parity['max_abs_diff']}, mean_abs={parity['mean_abs_diff']}, "
            f"min_cosine={parity['min_cosine']}"
        )
        for case_id, row in parity["per_case"].items():
            det = row.get("detections", {})
            print(
                f"  {case_id}: max_abs={row.get('max_abs_diff')} "
                f"cosine={row.get('cosine')} detections={det.get('torch_detections')}/"
                f"{det.get('onnx_detections')} matched={det.get('matched')}"
            )
    for backend, report in results.get("accuracy", {}).items():
        print(
            f"{backend}: P={report['precision']:.3f} R={report['recall']:.3f} "
            f"F1={report['f1']:.3f} mAP50={report['map50']:.3f} "
            f"meanIoU={report['mean_iou']:.3f} TP/FP/FN="
            f"{report['tp']}/{report['fp']}/{report['fn']}"
        )
    if not results.get("accuracy"):
        print("No detector predictions were produced; check model paths.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--annotations", type=Path, default=DEFAULT_ANNOTATIONS)
    parser.add_argument("--pdf-root", type=Path, default=default_pdf_root())
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--torch-model", type=Path, default=default_model_root() / "ic.pt")
    parser.add_argument("--onnx-model", type=Path, default=default_model_root() / "ic.onnx")
    parser.add_argument("--baseline-model", type=Path, default=ROOT / "lab/symbols.pt")
    parser.add_argument("--conf", type=float, default=0.25)
    parser.add_argument("--iou", type=float, default=0.45)
    args = parser.parse_args(argv)
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    results = run(
        args.annotations,
        args.pdf_root,
        args.out_dir,
        torch_model=args.torch_model,
        onnx_model=args.onnx_model,
        baseline_model=args.baseline_model,
        conf=args.conf,
        iou=args.iou,
    )
    _print_summary(results)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
