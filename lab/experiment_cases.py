"""Group component settings without merging different probes or different wiring."""

import math
import re

from .spice import MODELS, UNITS, SpiceRunner, expected, parse, resolve_model, scalar

MAX_CASES = 12
DRIVE = ("source", "output", "frequency", "amplitude", "waveform")
MISSING = {"?", "tbd", "unknown", "null", "none", "xxx", "variable", "unspecified"}


def seq(x):
    return x if isinstance(x, list) else []


def clean_value(value, *, kind=None, name=None):
    """Convert unambiguous unit suffixes without interpreting arbitrary expressions.

    When an LLM prints a passive's own symbolic name (e.g. 'R1 out 2 R1', 'R2 3 0 R2', 'C1 2 0 C')
    because no numerical value is printed in the handout, normalize it to '?' so the instructor
    is prompted to fill it rather than seeing an Invalid SPICE value error.
    """
    v = str(value).strip().replace("µ", "u").replace("μ", "u").replace("Ω", "Ω")
    if v.lower() in MISSING or not v or re.fullmatch(r"\{[^{}]+\}", v):
        return "?"
    if kind in ("R", "C", "L") and (
        (name and v.upper() == str(name).upper())
        or re.fullmatch(r"[RrCcLl](?:[A-Za-z_][A-Za-z0-9_]*|[0-9]{1,3}|_[A-Za-z0-9_]+)?", v)
    ):
        return "?"
    m = re.fullmatch(
        r"([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*"
        r"([Mm][Ee][Gg]|[fpnumkKMGT]?)\s*"
        r"(?:[ΩVFAHvh]|(?<=[pnumkKMGTg])f|[Oo]hms?)?",
        v,
    )
    if not m:
        return v
    prefix = m[2]
    if prefix.lower() == "meg" or prefix == "M":
        return m[1] + "meg"
    return m[1] + prefix.lower()


def sanitize_node(node):
    """Map schematic node labels like vin+, vin-, V+, out/2 into safe SPICE identifiers.

    Numeric rail labels such as +15V or -15V are preserved for rails() to infer supply rows.
    """
    raw = str(node or "").strip()
    if not raw:
        return raw
    if raw == "0" or raw.lower() in ("gnd", "ground"):
        return "0"
    if re.fullmatch(r"[-+]?\d+(?:\.\d+)?[vV]", raw):
        return raw
    s = raw.lower().replace("+", "_p").replace("-", "_m")
    s = re.sub(r"[^a-z0-9_]+", "_", s)
    s = re.sub(r"_+", "_", s).strip("_")
    if not s:
        return "n0"
    return s[:20]


def normal_net(raw, notes=None):
    rows = raw if isinstance(raw, list) else str(raw or "").splitlines()
    # Collect existing component names so single-letter parts (C, R, L) rename to C1, R1, L1
    # rather than opaque names like CAUTO6.
    parsed_lines = []
    used_names = set()
    for line in rows[:100]:
        parts = str(line).strip().split()
        if not parts or parts[0].startswith(("*", "'", "`")):
            continue
        parsed_lines.append(parts)
        if len(parts[0]) > 1:
            used_names.add(parts[0].upper())

    result = []
    mapped = []
    for parts in parsed_lines:
        kind = parts[0][0].upper()
        if len(parts[0]) == 1 and kind in "RLCVIDQME":
            n = 1
            while f"{kind}{n}" in used_names:
                n += 1
            parts[0] = f"{kind}{n}"
            used_names.add(parts[0])
        if kind in "RCLVI" and len(parts) >= 3:
            val = " ".join(parts[3:])
            if kind in "VI":
                val = re.sub(r"^DC\s+", "", val, flags=re.I)
            parts = parts[:3] + [clean_value(val, kind=kind, name=parts[0])]
        # Sanitize schematic node names (e.g. vin+ -> vin_p, vin- -> vin_m) across all component types
        n_pins = {"Q": 3, "M": 4, "E": 4}.get(kind, 2)
        if kind in "RCLVIDQME" and len(parts) >= 1 + n_pins:
            for idx in range(1, 1 + n_pins):
                parts[idx] = sanitize_node(parts[idx])
        if kind in "QDM" and len(parts) > 1:
            orig = parts[-1].upper()
            resolved = resolve_model(kind, orig)
            if resolved:
                if orig not in MODELS and (orig, resolved) not in mapped:
                    mapped.append((orig, resolved))
                parts[-1] = resolved
        result.append(" ".join(parts))
    if notes is not None and mapped:
        summary = ", ".join(f"{a}→{b}" for a, b in mapped[:6])
        notes.append(f"Mapped standard part models to built-in SPICE models ({summary}).")
    return "\n".join(result)[:6000]


def probe_choices(net):
    sources = []
    nodes = set()
    for line in net.splitlines():
        p = line.split()
        if len(p) < 4:
            continue
        if p[0][0].upper() == "V":
            sources.append(p[0])
        nodes.update(p[1:-1])
    return {"source": sources, "output": sorted(nodes - {"0"})}


def unknowns(net, cfg):
    missing = []
    for line in net.splitlines():
        fields = line.split()
        if fields and fields[-1] == "?" and fields[0][0].upper() in "RCLVIE":
            missing.append(fields[0].upper())
    for k in ("frequency", "amplitude"):
        if k in cfg and str(cfg[k]).lower() in MISSING:
            missing.append("@" + k)
    for k, choices in probe_choices(net).items():
        name = str(cfg.get(k, "V1" if k == "source" else "out")).lower()
        if choices and name not in {str(option).lower() for option in choices}:
            missing.append("@" + k)
    return list(dict.fromkeys(missing))


def fill(net, cfg, answers, *, partial=False):
    net, cfg = split_sine(normal_net(net), cfg, [])
    cfg = {k: v for k, v in cfg.items() if k in DRIVE}
    for name in unknowns(net, cfg):
        raw_ans = answers.get(name, "")
        if partial and (name not in answers or not str(raw_ans).strip()):
            continue
        if name in ("@source", "@output"):
            value = str(raw_ans)
            if value not in probe_choices(net)[name[1:]]:
                raise ValueError("Select the source and output shown in the diagram.")
            cfg[name[1:]] = value
            continue
        val = clean_value(raw_ans)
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


def wiring_warnings(net):
    """Structural checks work even before the instructor supplies component values."""
    from collections import Counter

    from .electrical import check_rows

    rows = parse(net, allow_missing=True)
    counts = Counter(n for _, pins, _ in rows for n in pins)
    errors, notes = check_rows(rows, scalar)
    issues = errors + notes
    for name, pins, _ in rows:
        if not name.startswith("E"):
            continue
        out, _, plus, minus = pins
        for node, role in ((plus, "non-inverting (+)"), (minus, "inverting (-)"), (out, "output")):
            if node != "0" and counts[node] == 1:
                issues.append(f"{name} {role} pin {node} is open. Check the source diagram.")
        if plus == minus:
            issues.append(f"{name} inputs share node {plus}. Check the input polarity and wiring.")
        if plus != "0" and minus != "0":
            cross = [r for r, p, _ in rows if r.startswith("R") and set(p) == {plus, minus}]
            if cross and not any(out in p and plus in p for _, p, _ in rows):
                issues.append(f"{cross[0]} bridges both inputs. Verify the feedback path to {out}.")
        for n in (plus, minus):
            shunts = [r for r, p, _ in rows if r.startswith("R") and set(p) == {n, "0"}]
            if n != "0" and len(shunts) > 1:
                issues.append(f"{', '.join(shunts)} are parallel to ground at {n}. Check the divider supply.")
    for name, (c, b, e), _model in (r for r in rows if r[2] == "QNPN" and r[0].startswith("Q")):
        for other, legs, model in rows:
            if other.startswith("Q") and model == "QPNP" and legs == [c, b, e]:
                issues.append(
                    f"{name} and {other} share all three nodes. Check collector and emitter order. "
                    "In a complementary follower, the collectors go to separate rails."
                )
    return issues


def diagnostics(net, cfg):
    """Warn on common transcription mistakes even when SPICE can find a solution."""
    from collections import Counter

    rows = parse(net)
    counts = Counter(n for _, nodes, _ in rows for n in nodes)
    issues = []
    # Ideal op-amps (E*) have no power pins, so standalone DC rail sources (Vcc/Vee)
    # kept for rail-clipping reference should not trigger false single-ended wire warnings.
    has_ideal_opamp = any(name.startswith("E") for name, _, _ in rows)
    rail_only_nodes = set()
    if has_ideal_opamp:
        for name, nodes, val in rows:
            if name.startswith("V") and "0" in nodes:
                other = nodes[0] if nodes[1] == "0" else nodes[1]
                if counts[other] == 1 and scalar_or_none(val) is not None:
                    rail_only_nodes.add(other)
    lone = [n for n, k in counts.items() if n != "0" and k == 1 and n not in rail_only_nodes]
    if lone:
        issues.append(
            "Check single-ended wires at " + ", ".join(lone) + ". Each appears on only one pin."
        )
    out = str(cfg.get("output", "out")).lower()
    if any(name.startswith("V") and set(nodes) == {out, "0"} for name, nodes, _ in rows):
        issues.append(
            "The output is fixed by an ideal voltage source. Check the probe and current measurement."
        )
    if any(name.startswith("V") and nodes[0] == nodes[1] for name, nodes, _ in rows):
        issues.append("A voltage source is shorted.")
    from .layouts import single_stage
    from .spice import open_capacitors

    for name in sorted(open_capacitors(rows)):
        issues.append(
            f"{name} has an open terminal. The solver uses a 1 TΩ reference across its plates "
            "for DC stability. Check whether this lead should remain open."
        )

    stage = single_stage(rows)
    if stage and stage["top"] and stage["bottom"]:
        values = {k: scalar(v) for k, _, v in rows if k[0] in "VR"}
        high, low = values[stage["top"]], values[stage["bottom"]]
        if high + low:
            base = values[stage["supply"]] * low / (high + low)
            issues.append(
                f"Unloaded base divider: {base:.4g} V. Check {stage['top']} from supply to base "
                f"and {stage['bottom']} from base to ground against the diagram."
            )
    return issues


def rails(net, cfg, notes):
    """Canonicalize explicit numeric rail labels. Leave unnamed supplies for review."""
    from collections import Counter

    rows = [line.split() for line in net.splitlines() if line.strip()]
    pin_counts = Counter(n.lower() for r in rows for n in r[1:-1])
    replacements = {}
    for row in rows:
        for i, node in enumerate(row[1:-1], 1):
            low = node.lower()
            if low in ("gnd", "ground"):
                row[i] = "0"
            elif re.fullmatch(r"[-+]?\d+(?:\.\d+)?[vV]", node):
                alias = "rail_" + node[:-1].replace("-", "n").replace("+", "p").replace(".", "_")
                replacements[alias] = node[:-1]
                row[i] = alias
            # A lone n1, p3 or m2 is normally a node, not a power supply.
            # Only infer unsigned shorthand when corroborated by a paired rail.
            elif (low.startswith(("rail_", "v")) or (
                low.startswith("m") and low[1:] in pin_counts and row[0][0].upper() in "QM"
            )) and pin_counts[low] == 1 and re.fullmatch(r"(?:rail_|v)?([mpn])(\d+(?:\.\d+)?)", low):
                m = re.fullmatch(r"(?:rail_|v)?([mpn])(\d+(?:\.\d+)?)", low)
                sign = "-" if m[1] in ("m", "n") else ""
                alias = f"rail_{'n' if sign else 'p'}{m[2].replace('.', '_')}"
                replacements[alias] = sign + m[2]
                row[i] = alias
    # If a negative rail like m15 was inferred and its positive twin '15' sits single-ended on a device pin, infer +15 V too.
    neg_mags = {v[1:] for v in replacements.values() if v.startswith("-")}
    if neg_mags:
        for row in rows:
            if row[0][0].upper() in "QM":
                for i, node in enumerate(row[1:-1], 1):
                    if node in neg_mags and pin_counts[node.lower()] == 1:
                        alias = f"rail_p{node.replace('.', '_')}"
                        replacements[alias] = node
                        row[i] = alias
    supplies = [r for r in rows if r[0][0].upper() == "V" and len(r) == 4]
    for node, value in replacements.items():
        if not any(node in r[1:3] for r in supplies):
            name = "VRAIL" + str(len(supplies) + 1)
            while any(name == r[0].upper() for r in rows):
                name += "A"
            supply = [name, node, "0", value]
            supplies.append(supply)
            rows.append(supply)
            notes.append(
                f"Inferred {value} V from a printed rail label. Verify supply and polarity."
            )
    if not cfg.get("source") and len(supplies) == 1:
        cfg["source"] = supplies[0][0]
        if scalar_or_none(supplies[0][-1]) not in (None, 0):
            cfg.setdefault("amplitude", 0)
            notes.append("DC supply selected. Check the intended excitation.")
    return "\n".join(" ".join(r) for r in rows)


def signal_inputs(net, cfg, notes):
    """Provide an explicit reviewable single-ended stimulus for a two-input pair."""
    from collections import Counter

    rows = [line.split() for line in net.splitlines() if line.strip()]
    q = [r for r in rows if len(r) == 5 and r[0].upper().startswith("Q")]
    pins = Counter(n.lower() for r in rows for n in r[1:-1])
    names = {r[0].upper() for r in rows}
    for a in q:
        for b in q:
            if a == b or a[3] != b[3] or a[3] == "0" or a[2] == b[2] or a[-1] != b[-1]:
                continue
            left, right = a[2].lower(), b[2].lower()
            if pins[right] != 1 or "VREFIN" in names:
                continue
            requested = str(cfg.get("source", "")).lower().replace(" ", "").split(",")
            if pins[left] == 1 and requested == [left, right] and "VSIGNAL" not in names:
                rows.append(["VSIGNAL", left, "0", "0"])
                cfg["source"] = "VSIGNAL"
            elif pins[left] != 2 or not any(
                r[0].lower() == requested[0]
                and len(r) == 4
                and r[1].lower() == left
                and r[2] == "0"
                and scalar_or_none(r[-1]) == 0
                for r in rows
            ):
                continue
            rows.append(["VREFIN", right, "0", "0"])
            notes.append(
                f"Inferred single-ended drive at {left}, with {right} held at zero. Confirm the input mode."
            )
            return "\n".join(" ".join(r) for r in rows)
    return net


def scalar_or_none(value):
    try:
        return scalar(value)
    except ValueError:
        return None


def split_sine(net, config, notes):
    """Translate a single three-parameter SPICE sine into the simulator's drive fields."""
    rows = net.splitlines()
    candidates = []
    for i, row in enumerate(rows):
        fields = row.split(maxsplit=3)
        if len(fields) != 4 or not fields[0].upper().startswith("V"):
            continue
        m = re.fullmatch(r"(?i)sin(?:e)?\s*\(\s*([^()]+?)\s*\)", fields[3])
        if not m:
            continue
        args = re.split(r"(?:\s*,\s*|\s+)", m[1])
        if len(args) != 3:
            continue
        try:
            offset, peak, hz = (scalar(clean_value(a)) for a in args)
        except ValueError:
            continue
        if peak < 0 or hz <= 0:
            continue
        candidates.append((i, fields, offset, peak, hz))
    if not candidates:
        return net, config
    if len(candidates) == 1:
        primary = candidates[0]
        others = []
    else:
        wanted = str(config.get("source", "")).lower()
        primary = next(
            (c for c in candidates if c[1][0].lower() == wanted),
            next((c for c in candidates if c[3] > 0), candidates[0]),
        )
        others = [c for c in candidates if c is not primary]
        notes.append(
            f"Multiple sine sources detected; using {primary[1][0]} as the AC drive and holding "
            + ", ".join(c[1][0] for c in others)
            + " at DC offset. Review multi-source excitation."
        )
    i, fields, offset, peak, hz = primary
    drive = dict(source=fields[0], amplitude=peak, frequency=hz, waveform="sine")
    if any(k in config and str(config[k]).lower() != str(v).lower() for k, v in drive.items()):
        notes.append(
            "Source and drive settings differ. Using the sine row. Verify the peak voltage and frequency."
        )
    rows[i] = " ".join([*fields[:3], str(offset) if offset else "0"])
    for j, ofields, ooffset, _, _ in others:
        rows[j] = " ".join([*ofields[:3], str(ooffset) if ooffset else "0"])
    return "\n".join(rows), {**config, **drive}


def prepare(raw):
    c = dict(raw)
    c["uncertainties"] = [str(s)[:350] for s in seq(c.get("uncertainties"))[:8]]
    c["netlist"] = normal_net(c.get("netlist"), notes=c["uncertainties"])
    cfg = c.get("config")
    cfg = {k: v for k, v in cfg.items() if k in DRIVE} if isinstance(cfg, dict) else {}
    if cfg.get("output"):
        cfg["output"] = sanitize_node(cfg["output"])
    for key in ("amplitude", "frequency"):
        if key in cfg:
            try:
                cfg[key] = scalar(clean_value(cfg[key]))
            except ValueError:
                cfg[key] = "?"
    c["config"] = cfg
    c["netlist"], cfg = split_sine(c["netlist"], cfg, c["uncertainties"])
    c["config"] = cfg
    c["netlist"] = rails(c["netlist"], cfg, c["uncertainties"])
    c["netlist"] = signal_inputs(c["netlist"], cfg, c["uncertainties"])
    if cfg.get("waveform") == "dc" or (cfg.get("frequency") == 0 and cfg.get("amplitude") == 0):
        cfg.update(amplitude=0, frequency=1000, waveform="sine")
        c["uncertainties"].append(
            "DC only. The AC probe uses 1 kHz and the transient input amplitude is zero."
        )
    if not isinstance(c.get("readings"), list):
        c["readings"] = []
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
    if (
        "phase" in str(c.get("metrics"))
        and cfg.get("waveform") == "square"
        and not any("small-signal AC" in note for note in c["uncertainties"])
    ):
        c["uncertainties"].append("Phase is for small-signal AC analysis.")
    return c


def signature(c):
    rows = parse(c["netlist"], allow_missing=True)
    pins = []
    for name, nodes, val in rows:
        if name[0] in "RLC":
            nodes = sorted(nodes)
        pins.append((name, tuple(nodes), val if name[0] in "QDMVI" or val == "?" else ""))
    return (tuple(sorted(pins)), tuple(str(c["config"].get(k, "")).lower() for k in DRIVE))


def group(circuits):
    """Return grouped drafts and a mapping from source indices to group indices."""
    groups = []
    keys = {}
    indices = {}
    for idx, item in enumerate(circuits, 1):
        if not isinstance(item, dict):
            continue
        raw = item.get("netlist")
        lines = raw if isinstance(raw, list) else str(raw).splitlines()
        if any(str(line).strip() in ("...", "…") for line in lines):
            continue  # model echoed a schema placeholder, preserve original step indices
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
            orig = {name: val for name, _, val in parse(base["netlist"], allow_missing=True)}
            changes = {
                name: val
                for name, _, val in parse(c["netlist"], allow_missing=True)
                if name[0] in "RLCE"
                and val != "?"
                and orig.get(name) not in (None, "?")
                and scalar(val) != scalar(orig[name])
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


def settings(net, variants, *, warnings=None):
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
            if warnings is not None:
                warnings.append("Skipped an incomplete extra setting entry.")
                continue
            raise ValueError("Each setting needs component names and values.")
        diff = {}
        skip_reason = None
        for k, v in entry["values"].items():
            key = str(k).upper()
            if key not in values:
                skip_reason = f"Unknown adjustable component {key[:25]}."
                break
            val = clean_value(v)
            if val == "?":
                skip_reason = f"Component {key[:25]} value is not specified in handout (?)."
                break
            try:
                num = scalar(val)
            except ValueError as ex:
                skip_reason = str(ex)
                break
            if not math.isclose(num, values[key], rel_tol=1e-12):
                diff[key] = val
        if skip_reason:
            if warnings is not None:
                lbl = str(entry.get("label") or "extra setting")[:60]
                warnings.append(f"Skipped setting '{lbl}': {skip_reason}")
                continue
            raise ValueError(skip_reason)
        key = tuple(sorted((k, scalar(v)) for k, v in diff.items()))
        if not diff or key in seen:
            continue
        if len(results) >= MAX_CASES:
            if warnings is not None:
                warnings.append(f"Kept the first {MAX_CASES} extra settings.")
                break
            raise ValueError(f"Keep up to {MAX_CASES} extra settings per circuit.")
        seen.add(key)
        label = ", ".join(f"{k}={v}" for k, v in diff.items())
        results.append({"values": diff, "label": label[:120]})
    return results


def run_variants(net, cfg, variants, *, warnings=None):
    """Recompute the targets locally. Never accept expected numbers from a client."""
    validated = settings(net, variants, warnings=warnings)
    if not validated:
        return []
    rows = parse(net)
    engine = SpiceRunner()
    successful = []
    for step in validated:
        changed = "\n".join(
            " ".join([key, *nodes, step["values"].get(key, val)]) for key, nodes, val in rows
        )
        try:
            sim = engine.run(changed, cfg)
        except ValueError as ex:
            if warnings is None:
                raise
            warnings.append(f"Setting {step['label']} could not be simulated: {ex}")
            continue
        successful.append(step)
        step["simulation"] = {
            k: sim[k] for k in [*UNITS, "amplitude", "waveform", "ac"] if k in sim
        }
    return successful


def target(sim, reading):
    i = reading.get("setting", 0)
    if not isinstance(i, int) or i < 0 or i > len(sim.get("variants", [])):
        raise ValueError("Choose an existing circuit setting.")
    source = sim["variants"][i - 1]["simulation"] if i else sim
    return expected(source, reading["metric"], reading.get("frequency"))
