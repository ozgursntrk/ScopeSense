"""Optional Cog entry point for the reference-conditioned fault model."""

import json

import numpy as np
from cog import BasePredictor, Input, Path

from lab.classifier import classify, load
from lab.signals import read_csv


class Predictor(BasePredictor):
    def setup(self):
        self.model = load()

    def predict(
        self,
        samples: Path = Input(description="CSV with seconds and volts"),
        frequency: float = Input(default=1000.0, gt=0),
        vpp: float = Input(default=2.0, gt=0),
        offset: float = Input(default=0.0),
    ) -> str:
        t, y = read_csv(samples.read_bytes())
        x = np.arange(1024) / (256 * frequency)
        sine = offset + vpp / 2 * np.sin(2 * np.pi * frequency * x)
        reference = dict(
            frequency=frequency, vpp=vpp, offset=offset, wave=np.column_stack([x, sine])
        )
        return json.dumps(classify(t, y, reference) or {"label": "Uncertain"})
