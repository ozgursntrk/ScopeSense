"""Student against the PyTorch network: which fault is in this waveform?"""

from django.core import signing


ROUNDS = 5
NAMES = {
    "Normal": "Nothing wrong",
    "Clipping": "Clipped",
    "DC offset": "Shifted up or down",
    "Wrong frequency": "Wrong frequency",
    "Excess noise": "Noisy",
    "Distortion": "Bent out of shape",
}


def _batch(seed):
    """Five waveforms the network has never seen, one per fault."""
    import numpy as np

    from .. import classifier

    x, y = classifier.generate(60, 100000 + seed)
    rng = np.random.default_rng(seed)
    kinds = rng.permutation(6)[:ROUNDS]
    picks = [int(rng.choice([i for i in range(60) if int(y[i]) == k])) for k in kinds]
    return x, y, picks


def available():
    try:
        import torch  # noqa: F401
    except ImportError:
        return False
    return True


def deal(seed):
    x, _, picks = _batch(seed)
    return {
        "token": signing.dumps(seed, salt="beat-the-net"),
        "choices": [{"id": k, "label": v} for k, v in NAMES.items()],
        "rounds": [
            {"wave": x[i, 0].numpy().round(3).tolist(), "reference": x[i, 1].numpy().round(3).tolist()}
            for i in picks
        ],
    }


def reveal(token, number, guess):
    import torch

    from .. import classifier

    try:
        seed = signing.loads(token, salt="beat-the-net", max_age=7200)
    except signing.BadSignature as ex:
        raise ValueError("This game has ended. Start a new one.") from ex
    if number not in range(ROUNDS) or guess not in NAMES:
        raise ValueError("Pick one of the answers.")
    x, y, picks = _batch(seed)
    i = picks[number]
    truth = classifier.LABELS[int(y[i])]
    with torch.no_grad():
        p = torch.softmax(classifier.load()(x[i : i + 1]), 1)[0]
    order = p.argsort(descending=True)[:3].tolist()
    return {
        "truth": truth,
        "label": NAMES[truth],
        "you": guess == truth,
        "net": classifier.LABELS[order[0]] == truth,
        "net_said": [{"label": NAMES[classifier.LABELS[j]], "sure": round(float(p[j]), 3)} for j in order],
    }
