"""Create reproducible synthetic inputs. Run from the repository root."""

from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from reportlab.pdfgen.canvas import Canvas

from lab.spice import SpiceRunner

out = Path(__file__).parent
net = "V1 in 0 0\nR1 in out 1k\nC1 out 0 100n"
ref = SpiceRunner().run(net, {})
t = np.arange(2500) * 2e-6
clean = ref["vpp"] / 2 * np.sin(2 * np.pi * 1000 * t + np.radians(ref["phase"]))
for name, y in [
    ("normal", clean),
    ("clipping", np.clip(clean, -0.5, 0.5)),
    ("offset", clean + 0.32),
    ("noisy", clean + 0.12 * np.random.default_rng(471).normal(size=t.shape)),
]:
    np.savetxt(
        out / (name + ".csv"),
        np.column_stack([t, y]),
        delimiter=",",
        header="time_s,voltage_V",
        comments="",
    )
im = Image.new("RGB", (1200, 800), "#0c2134")
d = ImageDraw.Draw(im)
for i in range(11):
    d.line((i * 120, 0, i * 120, 800), fill="#465562", width=2)
for i in range(9):
    d.line((0, i * 100, 1200, i * 100), fill="#465562", width=2)
d.line(
    [(j * 1200 / 2500, 400 - v * 200) for j, v in enumerate(clean)],
    fill="#ffe033",
    width=4,
)
d.text(
    (19, 14),
    "CH1  500 mV/div      Time  500 us/div",
    fill="white",
    font=ImageFont.load_default(size=30),
)
d.text(
    (18, 744),
    "Vpp 1.69 V     RMS 599 mV     Freq 1.00 kHz     Mean 0 V",
    fill="white",
    font=ImageFont.load_default(size=30),
)
im.save(out / "scope.png")
c = Canvas(str(out / "RC-handout.pdf"), pagesize=(595, 740))
c.setFillColorRGB(0.06, 0.19, 0.26)
c.setFont("Helvetica-Bold", 12)
c.drawString(
    48,
    678,
    "SCOPESENSE     /     ANALOG LAB                                  EXPERIMENT  01",
)
c.setFont("Helvetica-Bold", 26)
c.drawString(48, 625, "RC low-pass filter")
c.setFont("Helvetica", 12)
c.drawString(48, 594, "Apply a 1 kHz sine wave with 1 V peak amplitude and zero DC offset.")
c.drawString(48, 574, "Measure the output at node out with respect to ground (0).")
c.setLineWidth(1.8)
c.circle(120, 455, 24)
c.line(120, 479, 120, 525)
c.line(120, 525, 225, 525)
p = c.beginPath()
p.moveTo(225, 525)
for i in range(7):
    p.lineTo(232 + i * 12, 525 + (-1) ** i * 10)
p.lineTo(311, 525)
p.lineTo(408, 525)
p.lineTo(408, 463)
c.drawPath(p)
c.line(385, 463, 431, 463)
c.line(385, 447, 431, 447)
c.line(408, 447, 408, 386)
c.line(408, 386, 120, 386)
c.line(120, 386, 120, 431)
for i in range(3):
    c.line(250 + 5 * i, 386 - i * 5, 278 - 5 * i, 386 - i * 5)
for x, y, label in [
    (72, 452, "V1"),
    (128, 533, "in"),
    (232, 546, "R1 = 1 kOhm"),
    (414, 524, "out"),
    (438, 451, "C1 = 100 nF"),
    (282, 373, "0"),
]:
    c.drawString(x, y, label)
c.setFont("Helvetica-Bold", 15)
c.drawString(48, 322, "Netlist")
c.setFont("Courier", 12)
for i, line in enumerate(net.splitlines()):
    c.drawString(48, 296 - 18 * i, line)
c.setFont("Helvetica-Bold", 15)
c.drawString(48, 210, "Pre-lab")
c.setFont("Helvetica", 12)
c.drawString(48, 186, "Calculate the RC time constant in seconds.")
c.setFont("Helvetica-Bold", 15)
c.drawString(48, 140, "Measurements")
c.setFont("Helvetica", 12)
c.drawString(
    48,
    115,
    "Output Vpp (V)     |     Output RMS (V)     |     Gain (dB)     |     Phase (deg)",
)
c.drawString(48, 90, "Compare each result to the simulation using a 5% tolerance.")
c.save()
