"""Group component settings without merging different probes or different wiring."""

import math
import re

from .spice import UNITS, SpiceRunner, expected, parse, scalar

MAX_CASES = 12
DRIVE = ("source", "output", "frequency", "amplitude", "waveform")
MISSING = {"?", "tbd", "unknown", "null", "none", "xxx", "variable", "unspecified"}


def seq(x):
    return x if isinstance(x, list) else []


def clean_value(value):
    """Convert unambiguous unit suffixes without interpreting arbitrary expressions."""
    v = str(value).strip().replace("µ", "u").replace("μ", "u").replace("Ω", "Ω")
    if v.lower() in MISSING or not v or re.fullmatch(r"\{[^{}]+\}", v):
        return "?"
    m = re.fullmatch(
        r"([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*(meg|[fpnumkKMGT]?)\s*(?:[ΩVFAH]|[Oo]hms?)?",
        v,
    )
    if not m:
        return v
    return m[1] + ("meg" if m[2] == "M" else m[2])


def normal_net(raw):
    rows = raw if isinstance(raw, list) else str(raw or "").splitlines()
    result = []
    for line in rows[:100]:
        parts = str(line).strip().split()
        if not parts or parts[0].startswith(("*", "'", "" + chr(96))):
            continue
        kind = parts[0][0].upper()
        if kind in "RCLVI" and len(parts) >= 3:
            val = " ".join(parts[3:])
            if kind in "VI":
                val = re.sub(r"^DC\s+", "", val, flags=re.I)
            parts = parts[:3] + [clean_value(val)]
        if kind in "QDM" and len(parts) > 1:
            parts[-1] = {
                "2N3904": "QNPN",
                "2N3906": "QPNP",
                "1N4148": "D1N4148",
                "NPN": "QNPN",
                "PNP": "QPNP",
                "NMOS": "MN",
                "PMOS": "MP",
            }.get(parts[-1].upper(), parts[-1])
        result.append(" ".join(parts))
    return "\n".join(result)[:6000]


def unknowns(net, cfg):
    missing = []
    for line in net.splitlines():
        fields = line.split()
        if fields and fields[-1] == "?" and fields[0][0].upper() in "RCLVIE":
            missing.append(fields[0].upper())
    for k in ("frequency", "amplitude"):
        if k in cfg and str(cfg[k]).lower() in MISSING:
            missing.append("@" + k)
    return list(dict.fromkeys(missing))


def fill(net, cfg, answers):
    net = normal_net(net)
    cfg = {k: v for k, v in cfg.items() if k in DRIVE}
    for name in unknowns(net, cfg):
        val = clean_value(answers.get(name, "?"))
        if val == "?":
            raise ValueError(f"Enter a value for {name.lstrip('@')}.")
        n = scalar(val)
        if name.startswith("@"):
            cfg[name[1:]] = n
        else:
            net = "\n".join(
                line.rsplit(" ", 1)[0] + " " + val
                if line.split()[0].upper() == name and line.endswith(" ?")
                else line
                for line in net.splitlines()
            )
    return net, cfg


def prepare(raw):
    c = dict(raw)
    c["netlist"] = normal_net(c.get("netlist"))
    cfg = c.get("config")
    cfg = {k: v for k, v in cfg.items() if k in DRIVE} if isinstance(cfg, dict) else {}
    for key in ("amplitude", "frequency"):
        if key in cfg:
            try:
                cfg[key] = scalar(clean_value(cfg[key]))
            except ValueError:
                cfg[key] = "?"
    c["config"] = cfg
    c["uncertainties"] = [str(s)[:350] for s in seq(c.get("uncertainties"))[:8]]
    if not c.get("readings"):
        freqs = seq(c.get("frequencies"))
        metrics = [m for m in seq(c.get("metrics")) if isinstance(m, str) and m in UNITS]
        c["readings"] = [
            {"metric": m, "label": m.upper(), **({"frequency": f} if f is not None else {})}
            for m in metrics
            for f in (freqs[:30] if m in ("gain", "phase") and freqs else [None])
        ]
    c["questions"] = [{"text": q} if isinstance(q, str) else q for q in seq(c.get("questions"))]
    c["variants"] = seq(c.get("variants")).copy()
    return c


def signature(c):
    rows = parse(c["netlist"])
    pins = []
    for name, nodes, val in rows:
        if name[0] in "RLC":
            nodes = sorted(nodes)
        pins.append((name, tuple(nodes), val if name[0] in "QDMVI" else ""))
    return (tuple(sorted(pins)), tuple(str(c["config"].get(k, "")).lower() for k in DRIVE))


def group(circuits):
    """Return grouped drafts and a mapping from source indices to group indices."""
    groups = []
    keys = {}
    indices = {}
    for idx, item in enumerate(circuits, 1):
        if not isinstance(item, dict):
            continue
        c = prepare(item)
        try:
            key = signature(c)
        except ValueError:
            key = ("incomplete", idx)
        if key not in keys:
            keys[key] = len(groups)
            groups.append(c)
        else:
            base = groups[keys[key]]
            orig = {name: val for name, _, val in parse(base["netlist"])}
            changes = {
                name: val
                for name, _, val in parse(c["netlist"])
                if name[0] in "RLCE" and scalar(val) != scalar(orig[name])
            }
            if changes:
                base["variants"].append(
                    {"label": c.get("figure") or c.get("title"), "values": changes}
                )
            for variant in c["variants"]:
                if isinstance(variant, dict) and isinstance(variant.get("values"), dict):
                    base["variants"].append({**variant, "values": {**changes, **variant["values"]}})
            for field in ("readings", "questions", "uncertainties"):
                for value in seq(c.get(field)):
                    if value not in base[field]:
                        base[field].append(value)
        indices[idx] = keys[key] + 1
    return groups, indices


def settings(net, variants):
    """Validate overrides against the actual components and remove duplicate settings."""
    if not variants:
        return []
    if not isinstance(variants, list):
        raise ValueError("Expected a list of component settings.")
    values = {k: scalar(v) for k, _, v in parse(net) if k[0] in "RLCVIE"}
    seen = set()
    results = []
    for entry in variants[:60]:
        if not isinstance(entry, dict) or not isinstance(entry.get("values"), dict):
            raise ValueError("Each setting needs component names and values.")
        diff = {}
        for k, v in entry["values"].items():
            key = str(k).upper()
            if key not in values:
                raise ValueError(f"Unknown adjustable component {key[:25]}.")
            val = clean_value(v)
            if not math.isclose(scalar(val), values[key], rel_tol=1e-12):
                diff[key] = val
        key = tuple(sorted((k, scalar(v)) for k, v in diff.items()))
        if not diff or key in seen:
            continue
        if len(results) >= MAX_CASES:
            raise ValueError(f"Keep up to {MAX_CASES} extra settings per circuit.")
        seen.add(key)
        label = ", ".join(f"{k}={v}" for k, v in diff.items())
        results.append({"values": diff, "label": label[:120]})
    return results


def run_variants(net, cfg, variants):
    """Recompute the targets locally. Never accept expected numbers from a client."""
    validated = settings(net, variants)
    if not validated:
        return []
    rows = parse(net)
    engine = SpiceRunner()
    for step in validated:
        changed = "\n".join(
            " ".join([key, *nodes, step["values"].get(key, val)]) for key, nodes, val in rows
        )
        sim = engine.run(changed, cfg)
        step["simulation"] = {
            k: sim[k] for k in [*UNITS, "amplitude", "waveform", "ac"] if k in sim
        }
    return validated


def target(sim, reading):
    i = reading.get("setting", 0)
    if not isinstance(i, int) or i < 0 or i > len(sim.get("variants", [])):
        raise ValueError("Choose an existing circuit setting.")
    source = sim["variants"][i - 1]["simulation"] if i else sim
    return expected(source, reading["metric"], reading.get("frequency"))
