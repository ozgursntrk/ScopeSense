"""Small reference-conditioned 1D CNN. No network or training during inference."""

from functools import lru_cache
from pathlib import Path

import numpy as np
import torch
from scipy.signal import resample
from torch import nn

LABELS = [
    "Normal",
    "Clipping",
    "DC offset",
    "Wrong frequency",
    "Excess noise",
    "Distortion",
]
WEIGHTS = Path(__file__).with_name("faults.pt")


class FaultNet(nn.Module):
    def __init__(self):
        super().__init__()
        self.layers = nn.Sequential(
            nn.Conv1d(2, 16, 9, padding=4),
            nn.BatchNorm1d(16),
            nn.ReLU(),
            nn.MaxPool1d(2),
            nn.Conv1d(16, 32, 7, padding=3),
            nn.BatchNorm1d(32),
            nn.ReLU(),
            nn.MaxPool1d(2),
            nn.Conv1d(32, 48, 7, padding=3),
            nn.BatchNorm1d(48),
            nn.ReLU(),
            nn.MaxPool1d(2),
            nn.Conv1d(48, 64, 5, padding=2),
            nn.ReLU(),
            nn.AdaptiveAvgPool1d(1),
            nn.Flatten(),
            nn.Linear(64, 6),
        )

    def forward(self, x):
        return self.layers(x)


def generate(size, seed):
    rng = np.random.default_rng(seed)

    def a(lo, hi):
        return rng.uniform(lo, hi, (size, 1))

    labels = np.arange(size) % 6
    t = np.arange(256) * np.pi / 32
    p = a(0, 6.28)
    x = t * a(0.99, 1.01) + p
    base = np.sin(x)
    y = base * a(0.91, 1.09) + a(-0.025, 0.025) + rng.normal(size=base.shape) * a(0.001, 0.025)
    for i, z in enumerate(
        [
            y,
            np.clip(y, -a(0.45, 0.84), a(0.44, 0.79)),
            y + a(0.16, 0.72) * np.sign(a(-1, 1)),
            np.sin(t * a(0.6, 0.85) * np.where(a(0, 1) > 0.5, 2, 1) + p),
            y + rng.normal(size=y.shape) * a(0.07, 0.25),
            y + a(0.14, 0.4) * np.sin(x * 3 + a(0, 6.28)),
        ]
    ):
        y[labels == i] = z[labels == i]
    return torch.tensor(
        np.stack([y, np.broadcast_to(np.sin(t), y.shape)], 1), dtype=torch.float32
    ), torch.tensor(labels, dtype=torch.long)


def train():
    torch.set_num_threads(4)
    torch.manual_seed(471)
    model = FaultNet()
    optim = torch.optim.AdamW(model.parameters(), lr=0.003)
    x, y = generate(7200, 42)
    for epoch in range(12):
        model.train()
        for ids in torch.randperm(len(y)).split(96):
            optim.zero_grad()
            loss = nn.functional.cross_entropy(model(x[ids]), y[ids])
            loss.backward()
            optim.step()
    model.eval()
    x, y = generate(1200, 73)
    with torch.no_grad():
        pred = model(x).argmax(1)
    print("Synthetic holdout", float((pred == y).float().mean()))
    print(torch.bincount(y * 6 + pred, minlength=36).reshape(6, 6))
    torch.save(model.state_dict(), WEIGHTS)


@lru_cache(maxsize=1)
def load():
    m = FaultNet()
    m.load_state_dict(torch.load(WEIGHTS, map_location="cpu", weights_only=True))
    return m.eval()


def classify(t, y, ref):
    span = 4 / ref["frequency"]
    amp = ref["vpp"] / 2
    if amp < 1e-5 or t[-1] - t[0] < span * 0.97 or len(y) < 100:
        return None
    x = np.interp(np.linspace(t[0], t[0] + span, 256, endpoint=False), t, y)
    wave = np.array(ref["wave"])
    base = resample(wave[:, 1], 256)
    z = np.stack([(x - ref["offset"]) / amp, (base - ref["offset"]) / amp])
    with torch.no_grad():
        p = torch.softmax(load()(torch.tensor(z[None], dtype=torch.float32)), 1)[0]
    return {
        "label": LABELS[int(p.argmax())] if float(p.max()) > 0.7 else "Uncertain",
        "confidence": round(float(p.max()), 3),
    }


if __name__ == "__main__":
    train()
