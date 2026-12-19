"""Low-frequency layout descriptors for finding a similar reviewed page."""

import json
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np


def descriptor(image):
    gray = np.asarray(image.convert("L"))
    reduced = cv2.resize(gray, (96, 96), interpolation=cv2.INTER_AREA)
    coefficients = cv2.dct((255 - reduced).astype("float32"))[:16, :16]
    return np.packbits(coefficients > np.median(coefficients)).tobytes().hex()


@lru_cache
def descriptors():
    return json.loads(Path(__file__).with_name("pages.json").read_text())


def suggest(image):
    features = int(descriptor(image), 16)
    distances = sorted(((features ^ int(v, 16)).bit_count(), k) for k, v in descriptors().items())
    best, key = distances[0]
    if best <= 48 and distances[1][0] - best >= 25:
        return key
    return None
