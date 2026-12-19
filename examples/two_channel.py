"""Grid-only calibration target, 10 × 8 divisions, 500 µs/div and 1 V/div on each channel."""

import math
from pathlib import Path

from PIL import Image, ImageDraw


def target():
    width, height = 1001, 801
    image = Image.new("RGB", (width, height), "#0a1d30")
    pen = ImageDraw.Draw(image)
    for x in range(0, width, 100):
        pen.line((x, 0, x, height), fill="#465c70")
    for y in range(0, height, 100):
        pen.line((0, y, width, y), fill="#465c70")
    for color, peak, deg in [("#ffdd28", 1, 0), ("#37e9ff", 2, -60)]:
        pen.line(
            [
                (x, 400 - round(100 * peak * math.sin(math.tau * x / 200 + math.radians(deg))))
                for x in range(width)
            ],
            fill=color,
            width=4,
        )
    return image


if __name__ == "__main__":
    target().save(Path(__file__).with_name("two_channel.png"))
