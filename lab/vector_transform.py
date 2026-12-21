"""Reversible 2D affine coordinate frame for rotation, shear, and scale normalization.

Maps any single figure from original PDF coordinates into a canonical axis-aligned
1.0x coordinate space where downstream symbol recognizers, wire tracers, gap guards,
and immutable ``NetResolver`` operate consistently, then maps every spatial output
(component bboxes, pins, wires, junctions, labels, ports, unknowns, and figure
boundaries) back to original PDF coordinates with analytical precision.
"""

from __future__ import annotations

import math


def _bbox_from_points(pts):
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return (min(xs), min(ys), max(xs), max(ys))


def unproject_rotated_box(w_raw: float, h_raw: float, theta_deg: float, text_len: int = 2) -> tuple[float, float]:
    """Recover approximate unrotated ``(W0, H0)`` from a PDF axis-aligned text bbox.

    When a PDF text run of unrotated dimensions ``(W0, H0)`` is rotated by angle
    ``theta``, its PDF axis-aligned bounding box has::

        w_raw = |cos(theta)| * W0 + |sin(theta)| * H0
        h_raw = |sin(theta)| * W0 + |cos(theta)| * H0

    Away from 45 degrees (``|cos^2 - sin^2| > 0.18``), this linear system has a
    direct closed-form inverse.  Near 45 degrees, ``W0 + H0 = (w_raw + h_raw) / (c + s)``
    is split using the text character count.
    """
    w_raw = max(float(w_raw), 0.1)
    h_raw = max(float(h_raw), 0.1)
    rad = math.radians(float(theta_deg))
    c = abs(math.cos(rad))
    s = abs(math.sin(rad))
    if s < 1e-3:
        return (w_raw, h_raw)
    if c < 1e-3:
        return (h_raw, w_raw)

    denom = c * c - s * s
    if abs(denom) > 0.18:
        w0 = (c * w_raw - s * h_raw) / denom
        h0 = (c * h_raw - s * w_raw) / denom
        floor = 0.15 * min(w_raw, h_raw)
        if w0 >= floor and h0 >= floor:
            return (w0, h0)

    # Near 45 deg or noisy font metrics: preserve exact sum W0 + H0.
    total = (w_raw + h_raw) / max(c + s, 1.0)
    n = max(1, min(int(text_len), 24))
    h0 = total / (1.0 + 0.55 * n)
    w0 = max(h0 * 0.5, total - h0)
    return (w0, h0)


class AffineFrame:
    """Invertible 2D affine normalization frame ``orig PDF <-> canonical 1.0x 0 deg``.

    Forward map::

        p_norm = A_fwd @ (p_orig - origin) + pivot_out

    Analytical inverse map::

        p_orig = A_inv @ (p_norm - pivot_out) + origin

    where ``A_fwd = diag(1/sx, 1/sy) @ U`` and ``U = [u1 | u2]^{-1}`` maps the
    figure's detected primary axis ``u1 = (cos t1, sin t1)`` to ``(1, 0)`` and
    secondary axis ``u2 = (cos t2, sin t2)`` (``t2 = t1 + 90 deg + shear_deg``)
    to ``(0, 1)``.  When ``shear_deg == 0``, ``U`` is an exact orthogonal rotation
    ``R(-theta_deg)``.  When ``theta_deg == 0`` and ``shear_deg == 0``, ``fwd``
    reduces identically to ``(x / sx, y / sy)``.
    """

    def __init__(
        self,
        *,
        origin: tuple[float, float],
        theta_deg: float = 0.0,
        shear_deg: float = 0.0,
        sx: float = 1.0,
        sy: float | None = None,
        pivot_out: tuple[float, float] | None = None,
    ):
        self.origin = (float(origin[0]), float(origin[1]))
        self.theta_deg = float(theta_deg)
        self.shear_deg = float(shear_deg)
        self.sx = max(0.05, float(sx))
        self.sy = self.sx if sy is None else max(0.05, float(sy))
        self.s_geom = math.sqrt(self.sx * self.sy)

        self.is_axis_aligned = abs(self.theta_deg) < 1e-6 and abs(self.shear_deg) < 1e-6

        t1 = math.radians(self.theta_deg)
        t2 = math.radians(self.theta_deg + 90.0 + self.shear_deg)
        c1, s1 = math.cos(t1), math.sin(t1)
        c2, s2 = math.cos(t2), math.sin(t2)
        det_u = c1 * s2 - s1 * c2  # = sin(t2 - t1) = cos(shear)
        if abs(det_u) < 0.25:
            # Degenerate shear guard: fall back to pure orthogonal rotation.
            self.shear_deg = 0.0
            t2 = t1 + math.pi / 2.0
            c2, s2 = math.cos(t2), math.sin(t2)
            det_u = 1.0

        # U = [u1 | u2]^{-1}
        u00, u01 = s2 / det_u, -c2 / det_u
        u10, u11 = -s1 / det_u, c1 / det_u

        # A_fwd = diag(1/sx, 1/sy) @ U
        self.a00, self.a01 = u00 / self.sx, u01 / self.sx
        self.a10, self.a11 = u10 / self.sy, u11 / self.sy

        # A_inv = [u1 | u2] @ diag(sx, sy)
        self.i00, self.i01 = c1 * self.sx, c2 * self.sy
        self.i10, self.i11 = s1 * self.sx, s2 * self.sy

        # Area/stroke-width scale factor sqrt(|det(A_inv)|)
        self.det_inv = abs(self.i00 * self.i11 - self.i01 * self.i10)
        self.linear_scale = math.sqrt(max(self.det_inv, 1e-9))

        if pivot_out is None:
            self.pivot_out = (self.origin[0] / self.sx, self.origin[1] / self.sy)
        else:
            self.pivot_out = (float(pivot_out[0]), float(pivot_out[1]))

    @classmethod
    def for_figure(
        cls,
        figure: dict,
        *,
        theta_deg: float = 0.0,
        shear_deg: float = 0.0,
        sx: float = 1.0,
        sy: float | None = None,
    ) -> AffineFrame:
        """Build a canonical frame for ``figure``, keeping all coordinates positive."""
        fb = figure["bbox"]
        origin = ((float(fb[0]) + float(fb[2])) / 2.0, (float(fb[1]) + float(fb[3])) / 2.0)
        frame = cls(
            origin=origin,
            theta_deg=theta_deg,
            shear_deg=shear_deg,
            sx=sx,
            sy=sy,
        )
        if frame.is_axis_aligned:
            return frame
        # Ensure all transformed figure points lie comfortably in positive space.
        xs = []
        ys = []
        for s in (*figure.get("drawable", ()), *figure.get("fills", ())):
            for p in s.get("points") or ():
                nx, ny = frame.fwd_pt(p)
                xs.append(nx)
                ys.append(ny)
        if xs and ys:
            min_x, min_y = min(xs), min(ys)
            shift_x = max(0.0, 40.0 - min_x)
            shift_y = max(0.0, 40.0 - min_y)
            if shift_x > 0.0 or shift_y > 0.0:
                frame = cls(
                    origin=origin,
                    theta_deg=theta_deg,
                    shear_deg=shear_deg,
                    sx=sx,
                    sy=sy,
                    pivot_out=(frame.pivot_out[0] + shift_x, frame.pivot_out[1] + shift_y),
                )
        return frame

    def fwd_pt(self, pt) -> tuple[float, float]:
        if self.is_axis_aligned:
            return (float(pt[0]) / self.sx, float(pt[1]) / self.sy)
        dx = float(pt[0]) - self.origin[0]
        dy = float(pt[1]) - self.origin[1]
        return (
            self.a00 * dx + self.a01 * dy + self.pivot_out[0],
            self.a10 * dx + self.a11 * dy + self.pivot_out[1],
        )

    def inv_pt(self, pt) -> tuple[float, float]:
        if self.is_axis_aligned:
            return (float(pt[0]) * self.sx, float(pt[1]) * self.sy)
        ux = float(pt[0]) - self.pivot_out[0]
        uy = float(pt[1]) - self.pivot_out[1]
        return (
            self.i00 * ux + self.i01 * uy + self.origin[0],
            self.i10 * ux + self.i11 * uy + self.origin[1],
        )

    def inv_pt_rounded(self, pt, digits: int = 2) -> list[float]:
        x, y = self.inv_pt(pt)
        return [round(x, digits), round(y, digits)]

    def inv_bbox_rounded(self, box, digits: int = 2) -> list[float]:
        if self.is_axis_aligned:
            return [
                round(float(box[0]) * self.sx, digits),
                round(float(box[1]) * self.sy, digits),
                round(float(box[2]) * self.sx, digits),
                round(float(box[3]) * self.sy, digits),
            ]
        corners = (
            self.inv_pt((box[0], box[1])),
            self.inv_pt((box[2], box[1])),
            self.inv_pt((box[2], box[3])),
            self.inv_pt((box[0], box[3])),
        )
        xs = [c[0] for c in corners]
        ys = [c[1] for c in corners]
        return [round(min(xs), digits), round(min(ys), digits), round(max(xs), digits), round(max(ys), digits)]

    def inv_orientation_deg(self, deg: float) -> float:
        rad = math.radians(float(deg))
        vx, vy = math.cos(rad), math.sin(rad)
        ox = self.i00 * vx + self.i01 * vy
        oy = self.i10 * vx + self.i11 * vy
        return round(math.degrees(math.atan2(oy, ox)), 2)

    def inv_scalar(self, val: float, digits: int = 2) -> float:
        return round(float(val) * self.linear_scale, digits)

    def transform_stroke(self, stroke: dict) -> dict:
        pts = tuple(self.fwd_pt(p) for p in stroke["points"])
        if self.is_axis_aligned:
            b = stroke["bbox"]
            nb = (
                float(b[0]) / self.sx,
                float(b[1]) / self.sy,
                float(b[2]) / self.sx,
                float(b[3]) / self.sy,
            )
        else:
            nb = _bbox_from_points(pts) if pts else (0.0, 0.0, 0.0, 0.0)
        w_raw = float(stroke.get("width", 1.0))
        norm_w = round(w_raw / self.linear_scale, 4) if w_raw > 0 else 0.0
        return {
            **stroke,
            "points": pts,
            "bbox": nb,
            "width": norm_w,
        }

    def transform_label(self, label: dict) -> dict:
        b = label["bbox"]
        if self.is_axis_aligned:
            nb = (
                float(b[0]) / self.sx,
                float(b[1]) / self.sy,
                float(b[2]) / self.sx,
                float(b[3]) / self.sy,
            )
            out = {**label, "bbox": nb, "_orig_bbox": tuple(float(v) for v in b)}
            if "size" in out and out["size"] is not None:
                out["size"] = float(out["size"]) / self.sy
            if "x" in out and out["x"] is not None:
                out["x"] = float(out["x"]) / self.sx
            if "y" in out and out["y"] is not None:
                out["y"] = float(out["y"]) / self.sy
            return out

        cx_orig = (float(b[0]) + float(b[2])) / 2.0
        cy_orig = (float(b[1]) + float(b[3])) / 2.0
        ncx, ncy = self.fwd_pt((cx_orig, cy_orig))
        w_raw = float(b[2]) - float(b[0])
        h_raw = float(b[3]) - float(b[1])
        txt = str(label.get("text") or "").strip()
        w0, h0 = unproject_rotated_box(w_raw, h_raw, self.theta_deg, max(1, len(txt)))
        nw = w0 / self.sx
        nh = h0 / self.sy
        nb = (ncx - nw / 2.0, ncy - nh / 2.0, ncx + nw / 2.0, ncy + nh / 2.0)
        out = {
            **label,
            "bbox": nb,
            "_orig_bbox": tuple(float(v) for v in b),
        }
        if "size" in out and out["size"] is not None:
            out["size"] = nh
        if "x" in out and out["x"] is not None:
            out["x"] = ncx
        if "y" in out and out["y"] is not None:
            out["y"] = ncy
        return out

    def transform_figure(self, figure: dict) -> tuple[dict, tuple[float, float]]:
        """Transform ``figure`` into canonical space and return ``(norm_fig, norm_bounds)``."""
        dr = [self.transform_stroke(s) for s in figure.get("drawable", ())]
        fl = [self.transform_stroke(s) for s in figure.get("fills", ())]
        lb = [self.transform_label(item) for item in figure.get("labels", ())]
        all_boxes = [s["bbox"] for s in (*dr, *fl) if s.get("bbox")]
        if self.is_axis_aligned:
            fb = figure["bbox"]
            nb = (
                float(fb[0]) / self.sx,
                float(fb[1]) / self.sy,
                float(fb[2]) / self.sx,
                float(fb[3]) / self.sy,
            )
        elif all_boxes:
            nb = (
                min(b[0] for b in all_boxes),
                min(b[1] for b in all_boxes),
                max(b[2] for b in all_boxes),
                max(b[3] for b in all_boxes),
            )
        else:
            nb = (0.0, 0.0, 0.0, 0.0)
        norm_fig = {
            **figure,
            "drawable": dr,
            "fills": fl,
            "labels": lb,
            "bbox": nb,
        }
        norm_page = (max(nb[2] + 60.0, 100.0), max(nb[3] + 60.0, 100.0))
        return norm_fig, norm_page

    def round_trip_error(self, points) -> float:
        """Return max Euclidean round-trip error ``||inv(fwd(p)) - p||`` over ``points``."""
        max_err = 0.0
        for p in points:
            q = self.inv_pt(self.fwd_pt(p))
            err = math.hypot(q[0] - float(p[0]), q[1] - float(p[1]))
            if err > max_err:
                max_err = err
        return max_err

    def to_metadata(self) -> dict:
        return {
            "origin": [round(self.origin[0], 3), round(self.origin[1], 3)],
            "theta_deg": round(self.theta_deg, 4),
            "shear_deg": round(self.shear_deg, 4),
            "sx": round(self.sx, 4),
            "sy": round(self.sy, 4),
            "linear_scale": round(self.linear_scale, 4),
        }
