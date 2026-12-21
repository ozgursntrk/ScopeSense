"""Instrument geometry and scale-independent trace recovery."""

import io
from dataclasses import dataclass

import cv2
import numpy as np
from PIL import Image, ImageOps


@dataclass
class Screen:
    image: np.ndarray
    panel: np.ndarray
    corners: np.ndarray
    style: str
    area: tuple
    divisions: tuple

    def grid(self):
        h, w = self.panel.shape[:2]
        left, t, r, b = self.area
        return self.panel[round(t * h) : round(b * h), round(left * w) : round(r * w)]


def load_image(raw):
    with Image.open(io.BytesIO(raw)) as im:
        if im.width * im.height > 72_000_000 or min(im.size) < 64:
            raise ValueError("Select a screen image between 64 px and 72 megapixels.")
        im.draft("RGB", (1800, 1300))
        im = ImageOps.exif_transpose(im)
        im.thumbnail((2000, 1500))
        return im.convert("RGB")


def order(p):
    pts = p.reshape(4, 2).astype(np.float32)
    s = pts.sum(1)
    d = pts[:, 0] - pts[:, 1]
    return pts[[s.argmin(), d.argmax(), s.argmax(), d.argmin()]]


def warp(img, p):
    w = int(max(np.linalg.norm(p[0] - p[1]), np.linalg.norm(p[2] - p[3])))
    h = int(max(np.linalg.norm(p[0] - p[3]), np.linalg.norm(p[1] - p[2])))
    mat = cv2.getPerspectiveTransform(
        p, np.float32([[0, 0], [w - 1, 0], [w - 1, h - 1], [0, h - 1]])
    )
    return cv2.warpPerspective(img, mat, (w, h))


def perspective_strength(corners):
    """Return a 0-1 keystone/tilt indicator from an ordered screen quadrilateral."""
    p = np.asarray(corners, dtype=np.float64).reshape(4, 2)
    if not np.isfinite(p).all():
        return 0.0
    top = np.linalg.norm(p[1] - p[0])
    bottom = np.linalg.norm(p[2] - p[3])
    left = np.linalg.norm(p[0] - p[3])
    right = np.linalg.norm(p[1] - p[2])
    ratios = [top / max(bottom, 1e-9), bottom / max(top, 1e-9), left / max(right, 1e-9), right / max(left, 1e-9)]
    warp = max(float(np.log(max(r, 1e-9))) for r in ratios)
    # Angle deviation from a rectangle: a strongly tilted phone photo is not 90 degrees.
    angles = []
    for i in range(4):
        a = p[(i - 1) % 4] - p[i]
        b = p[(i + 1) % 4] - p[i]
        denom = max(np.linalg.norm(a) * np.linalg.norm(b), 1e-9)
        angles.append(abs(float(np.degrees(np.arccos(np.clip(np.dot(a, b) / denom, -1, 1)))) - 90))
    return round(float(min(1.0, max(warp * 2.2, max(angles) / 35.0))), 3)


def _contour_quads(contour):
    hull = cv2.convexHull(contour)
    poly = cv2.approxPolyDP(hull, 0.035 * cv2.arcLength(hull, True), True)
    return [poly.reshape(4, 2)] if len(poly) == 4 else []


def _detect_grid_box(panel):
    """Trim bright outer status/menu strips on unfamiliar scope brands while keeping pure grids intact."""
    h, w = panel.shape[:2]
    if min(h, w) < 120:
        return (0.0, 0.0, 1.0, 1.0)
    gray = cv2.cvtColor(panel, cv2.COLOR_RGB2GRAY)
    dark = gray < 95
    # If the borders are already predominantly dark (pure grid image), leave full area untouched.
    border_dark = float(
        np.mean(
            np.concatenate(
                [
                    dark[: max(4, h // 20), :].ravel(),
                    dark[-max(4, h // 20) :, :].ravel(),
                    dark[:, : max(4, w // 20)].ravel(),
                    dark[:, -max(4, w // 20) :].ravel(),
                ]
            )
        )
    )
    if border_dark > 0.65:
        return (0.0, 0.0, 1.0, 1.0)
    row_dark = dark.mean(axis=1)
    col_dark = dark.mean(axis=0)
    ys = np.flatnonzero(row_dark > 0.55)
    xs = np.flatnonzero(col_dark > 0.55)
    if len(ys) < h * 0.45 or len(xs) < w * 0.45:
        return (0.0, 0.0, 1.0, 1.0)
    left, right = max(0.0, xs[0] / w), min(1.0, (xs[-1] + 1) / w)
    top, bottom = max(0.0, ys[0] / h), min(1.0, (ys[-1] + 1) / h)
    if right - left < 0.5 or bottom - top < 0.45:
        return (0.0, 0.0, 1.0, 1.0)
    return (round(left, 4), round(top, 4), round(right, 4), round(bottom, 4))


def locate(raw):
    img = np.array(load_image(raw))
    h, w = img.shape[:2]
    scale = min(1, 850 / max(h, w))
    sm = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(sm, cv2.COLOR_RGB2GRAY)
    hsv = cv2.cvtColor(sm, cv2.COLOR_RGB2HSV)
    height, width = gray.shape
    # A frameless screenshot/PNG is already a pure grid: skipping contour search avoids
    # mistaking the waveform gap for a trapezoidal screen panel.
    dark = gray < 85
    edge = max(4, min(height, width) // 20)
    border_dark = float(
        np.mean(
            np.concatenate(
                [
                    dark[:edge, :].ravel(),
                    dark[-edge:, :].ravel(),
                    dark[:, :edge].ravel(),
                    dark[:, -edge:].ravel(),
                ]
            )
        )
    )
    if border_dark > 0.85:
        strips = [
            sm[:edge, :].reshape(-1, 3),
            sm[-edge:, :].reshape(-1, 3),
            sm[:, :edge].reshape(-1, 3),
            sm[:, -edge:].reshape(-1, 3),
        ]
        border_median = np.median(np.concatenate(strips), axis=0)
        centre = sm[height // 4 : 3 * height // 4, width // 4 : 3 * width // 4]
        centre_median = np.median(centre.reshape(-1, 3), axis=0)
        # A dark room background can also make every edge dark. Only skip contour
        # search when the frame really shares the graticule's background colour.
        if np.linalg.norm(border_median - centre_median) < 20:
            rect = np.float32([[0, 0], [w - 1, 0], [w - 1, h - 1], [0, h - 1]])
            return Screen(img, img, rect, "grid", (0, 0, 1, 1), (10, 8))
    hh, ss, v = cv2.split(hsv)
    cool = (hh > 63) & (hh < 145) & (ss > 65)
    # Boundary gradient strength separates the real screen edge from JPEG chroma
    # halos or faint masks that otherwise win by enclosing a slightly larger area.
    grad_x = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    grad_y = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    grad_mag = cv2.magnitude(grad_x, grad_y)
    best = 0
    rect = None
    masks = [((gray < k) | cool).astype("uint8") * 255 for k in (60, 90, 120)]
    masks += [np.uint8(gray < 90) * 255, cv2.Canny(gray, 28, 90), cool.astype("uint8") * 255]
    masks.append(((gray < 150) | ((hh > 64) & (hh < 140) & (ss > 28))).astype("uint8") * 255)
    masks.append(
        (((gray < 138) | ((hh > 64) & (hh < 140) & (ss > 34))) & (hh != 0)).astype("uint8") * 255
    )
    masks.append(
        (
            (gray < 112)
            | (sm[:, :, 2].astype(float) > sm[:, :, 0] + 18.0)
            | (sm[:, :, 1].astype(float) > sm[:, :, 0] + 24.0)
        ).astype("uint8")
        * 255
    )
    for mask in masks:
        closed = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
        contours, _ = cv2.findContours(closed, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
        for contour in sorted(contours, key=cv2.contourArea, reverse=True)[:14]:
            area = cv2.contourArea(contour)
            if not 0.048 < area / (width * height) < 0.88:
                continue
            for raw_quad in _contour_quads(contour):
                p = order(raw_quad)
                if len(np.unique(p, axis=0)) != 4 or not cv2.isContourConvex(p):
                    continue
                lens = np.linalg.norm(p - np.roll(p, 1, axis=0), axis=1)
                ratio = (lens[1] + lens[3]) / (lens[0] + lens[2])
                if not 1.03 < ratio < 2.48 or min(lens) < 50 or area < 0.68 * cv2.contourArea(p):
                    continue
                sample = cv2.warpPerspective(
                    hsv,
                    cv2.getPerspectiveTransform(p, np.float32([[0, 0], [149, 0], [149, 99], [0, 99]])),
                    (150, 100),
                )
                hue, sat, light = cv2.split(sample)
                background = np.mean((light < 125) | ((hue > 65) & (hue < 143) & (sat > 65)))
                coloured = ((hue > 14) & (hue < 115)) | ((hue > 128) & (hue < 172))
                signal = coloured & (
                    ((sat > 60) & (light > 120)) | ((sat > 105) & (light > 70))
                )
                spread = signal[12:90, 10:120].any(0).mean()
                if background < 0.72 or spread < 0.08:
                    continue
                edge_strength = []
                p_int = np.round(p).astype(int)
                for edge_i in range(4):
                    a_pt = p_int[edge_i]
                    b_pt = p_int[(edge_i + 1) % 4]
                    steps = max(2, int(np.linalg.norm(b_pt - a_pt) / 6.0))
                    for fraction in np.linspace(0.0, 1.0, steps, endpoint=False):
                        x_pt = int(round(a_pt[0] * (1.0 - fraction) + b_pt[0] * fraction))
                        y_pt = int(round(a_pt[1] * (1.0 - fraction) + b_pt[1] * fraction))
                        x_pt = max(0, min(width - 1, x_pt))
                        y_pt = max(0, min(height - 1, y_pt))
                        edge_strength.append(float(grad_mag[y_pt, x_pt]))
                mean_edge = float(np.mean(edge_strength)) if edge_strength else 0.0
                edge_factor = 0.25 + min(1.0, mean_edge / 30.0)
                score = (
                    min(lens[1] / lens[3], lens[3] / lens[1], lens[2] / lens[0], lens[0] / lens[2])
                    ** 0.55
                    * area**0.5
                    * (background + 0.7 * spread)
                    * min(area / cv2.contourArea(p), 1)
                    * edge_factor
                )
                if score > best:
                    best, rect = score, p / scale
    if rect is None:
        rect = np.float32([[0, 0], [w - 1, 0], [w - 1, h - 1], [0, h - 1]])
        return Screen(img, img, rect, "grid", (0, 0, 1, 1), (10, 8))
    panel = warp(img, rect)
    small = cv2.resize(panel, (200, 120))
    a, b, c = cv2.split(cv2.cvtColor(small, cv2.COLOR_RGB2HSV))
    blue = (a > 62) & (a < 135) & (b > 68) & (c > 90)
    # Thin grid lines and trace strokes in low-resolution photos must not look like a
    # solid side-menu colour band; opening keeps only a real thick UI region.
    blue_solid = cv2.morphologyEx(
        blue.astype(np.uint8), cv2.MORPH_OPEN, np.ones((3, 3), np.uint8)
    ).astype(bool)
    band = blue_solid[13:103, 169:195].mean()
    aspect = panel.shape[1] / panel.shape[0]
    dark_blue = np.mean(
        (a[60:106, 20:165] > 109)
        & (a[60:106, 20:165] < 135)
        & (b[60:106, 20:165] > 150)
        & (c[60:106, 20:165] > 60)
    )
    sides = ((b > 70) & (c > 120))[13:105, :18].mean()
    if aspect > 1.50 and dark_blue > 0.055 and band < 0.25:
        return Screen(img, panel, rect, "split-spectrum", (0.11, 0.09, 0.85, 0.37), (12, 4))
    if aspect > 1.50 and sides < 0.30 and band < 0.6:
        if sides > 0.08:
            return Screen(img, panel, rect, "soft-keys", (0.114, 0.083, 0.86, 0.89), (12, 8))
        return Screen(img, panel, rect, "wide", (0.075, 0.065, 0.947, 0.90), (14, 8))
    if band > 0.33 or (aspect < 1.52 and band > 0.06):
        return Screen(img, panel, rect, "side-menu", (0.047, 0.075, 0.804, 0.885), (10, 8))
    area = _detect_grid_box(panel)
    style = "auto-grid" if area != (0.0, 0.0, 1.0, 1.0) else "grid"
    return Screen(img, panel, rect, style, area, (10, 8))
