import csv
import math
import re
from io import StringIO

import numpy as np
from scipy.optimize import minimize_scalar

_MAX_SAMPLES = 300_000
_MAX_ROWS = _MAX_SAMPLES + 20_000
_MAX_PREFIX_LINES = 2000

_TIME_UNITS = {
    "s": 1.0,
    "sec": 1.0,
    "secs": 1.0,
    "second": 1.0,
    "seconds": 1.0,
    "ms": 1e-3,
    "msec": 1e-3,
    "msecs": 1e-3,
    "millisecond": 1e-3,
    "milliseconds": 1e-3,
    "us": 1e-6,
    "usec": 1e-6,
    "usecs": 1e-6,
    "microsecond": 1e-6,
    "microseconds": 1e-6,
    "ns": 1e-9,
    "nsec": 1e-9,
    "nsecs": 1e-9,
    "nanosecond": 1e-9,
    "nanoseconds": 1e-9,
}
_VOLTAGE_UNITS = {
    "v": 1.0,
    "volt": 1.0,
    "volts": 1.0,
    "mv": 1e-3,
    "millivolt": 1e-3,
    "millivolts": 1e-3,
    "uv": 1e-6,
    "microvolt": 1e-6,
    "microvolts": 1e-6,
}
_TIME_NAMES = {"t", "time", "timestamp", "time_stamp", "zaman"}
_VOLTAGE_NAMES = {
    "v",
    "volt",
    "volts",
    "voltage",
    "gerilim",
    "vin",
    "vout",
    "v_in",
    "v_out",
    "input",
    "output",
    "in",
    "out",
}
_INDEX_NAMES = {
    "index",
    "idx",
    "i",
    "#",
    "no",
    "no.",
    "number",
    "sample",
    "sample #",
    "sample no",
    "sample no.",
    "sample number",
    "sample index",
    "sample_index",
    "sample id",
    "sample_id",
    "point",
    "points",
    "point #",
    "point no",
    "point no.",
    "point number",
    "row",
    "row #",
    "row no",
    "row no.",
    "row number",
    "sequence",
    "seq",
    "id",
    "unnamed",
    "unnamed: 0",
    "index_col",
    "n",
    "sira",
    "sıra",
}
_CHANNEL_RE = re.compile(
    r"^(?:ch|channel|chan|kanal)[\s_-]*\d+(?:[\s_-]*(?:voltage|volt|gerilim))?$"
)
_TIME_TAG_RE = (
    r"(?:(?:ch(?:annel)?|chan|kanal)[\s_-]*\d+|input|output|vin|vout|v_in|v_out)"
)
_TIME_RE = re.compile(
    rf"^(?:(?:{_TIME_TAG_RE})[\s_-]*)?"
    r"(?:t|time|timestamp|time_stamp|zaman)"
    rf"(?:[\s_-]*(?:{_TIME_TAG_RE}|\d+))?$"
)
_VOLTAGE_PREFIX_RE = re.compile(
    r"^(?:voltage|volt|gerilim)(?:[\s_-]*(?:ch(?:annel)?|kanal)?[\s_-]*\d+)?$"
)
_NUMBER_RE = re.compile(r"^[+-]?(?:(?:\d+(?:\.\d*)?)|(?:\.\d+))(?:[eE][+-]?\d+)?$")
_BRACKET_PATTERNS = (
    re.compile(r"\(\s*([^()]*?)\s*\)\s*$"),
    re.compile(r"\[\s*([^\[\]]*?)\s*\]\s*$"),
)
_UNIT_SYMBOL_RE = re.compile(r"^[A-Za-zµμΜ°%]{1,16}(?:/[A-Za-z]{1,4})?$")


def _normalize_unit_token(text):
    token = str(text).strip().strip('"\'')
    while len(token) >= 2 and (
        (token[0] == "(" and token[-1] == ")") or (token[0] == "[" and token[-1] == "]")
    ):
        token = token[1:-1].strip()
    token = token.replace("µ", "u").replace("μ", "u").replace("Μ", "u")
    return token.casefold()


def _unit_info(text):
    norm = _normalize_unit_token(text)
    if norm in _TIME_UNITS:
        return "time", _TIME_UNITS[norm], str(text).strip()
    if norm in _VOLTAGE_UNITS:
        return "voltage", _VOLTAGE_UNITS[norm], str(text).strip()
    return None


def _unit_symbol_like(text):
    raw = str(text).strip()
    if not raw:
        return False
    if _unit_info(raw) is not None:
        return True
    token = raw
    while len(token) >= 2 and (
        (token[0] == "(" and token[-1] == ")") or (token[0] == "[" and token[-1] == "]")
    ):
        token = token[1:-1].strip()
    return bool(_UNIT_SYMBOL_RE.fullmatch(token))


def _looks_like_unit_only(text):
    raw = str(text).strip()
    if not raw:
        return False
    if _unit_info(raw) is not None:
        return True
    wrapped = (
        len(raw) >= 2
        and ((raw[0] == "(" and raw[-1] == ")") or (raw[0] == "[" and raw[-1] == "]"))
    )
    return wrapped and _unit_symbol_like(raw)


def _parse_number(cell):
    s = str(cell).strip().replace("\u00a0", " ").strip()
    if not s:
        return None
    low = s.casefold()
    if low in {"nan", "+nan", "-nan"}:
        return float("nan")
    if low in {"inf", "+inf", "infinity", "+infinity"}:
        return float("inf")
    if low in {"-inf", "-infinity"}:
        return float("-inf")
    if "," in s and "." in s:
        return None
    if "," in s:
        if s.count(",") != 1:
            return None
        s = s.replace(",", ".")
    elif s.count(".") > 1:
        return None
    if not _NUMBER_RE.fullmatch(s):
        return None
    try:
        return float(s)
    except (ValueError, OverflowError):
        return None


def _base_role(base):
    name = re.sub(r"\s+", " ", str(base).strip().casefold())
    if not name:
        return None
    if name in _TIME_NAMES or _TIME_RE.fullmatch(name):
        return "time"
    if name in _INDEX_NAMES:
        return "index"
    if (
        name in _VOLTAGE_NAMES
        or _CHANNEL_RE.fullmatch(name)
        or _VOLTAGE_PREFIX_RE.fullmatch(name)
        or re.fullmatch(r"v[\s_-]*\d+", name)
    ):
        return "voltage"
    return None


def _split_unit(text):
    base = str(text).strip()
    bracket_units = []
    while True:
        matched = False
        for pattern in _BRACKET_PATTERNS:
            match = pattern.search(base)
            if match:
                bracket_units.insert(0, match.group(1).strip())
                base = base[: match.start()].strip()
                matched = True
                break
        if not matched:
            break
    if bracket_units:
        for content in reversed(bracket_units):
            if _unit_info(content) is not None:
                return base, content
        for content in reversed(bracket_units):
            if content:
                return base, content
    for separator in ("_", "/", "-"):
        if separator in base:
            head, _, tail = base.rpartition(separator)
            if head.strip() and _unit_info(tail.strip()) is not None:
                return head.strip(), tail.strip()
    parts = base.split()
    if len(parts) >= 2 and _unit_info(parts[-1]) is not None:
        return " ".join(parts[:-1]), parts[-1]
    return base.strip(), None


def _parse_header_cell(cell):
    raw = str(cell).strip()
    if not raw:
        return {
            "raw": raw,
            "kind": "empty",
            "base": "",
            "unit": None,
            "unit_info": None,
            "explicit": False,
        }
    if _looks_like_unit_only(raw):
        return {
            "raw": raw,
            "kind": "unit",
            "base": "",
            "unit": raw,
            "unit_info": _unit_info(raw),
            "explicit": True,
        }
    base, explicit_unit = _split_unit(raw)
    role = _base_role(base)
    unit_info = _unit_info(explicit_unit) if explicit_unit is not None else None
    if role is not None:
        kind = role
    elif explicit_unit is not None and unit_info is not None:
        kind = unit_info[0]
    else:
        kind = "unknown"
    return {
        "raw": raw,
        "kind": kind,
        "base": base,
        "unit": explicit_unit,
        "unit_info": unit_info,
        "explicit": explicit_unit is not None,
    }


def _classify_header_row(cells, values=None):
    if values is None:
        values = [_parse_number(cell) for cell in cells]
    if any(value is not None for value in values):
        return None
    infos = [_parse_header_cell(cell) for cell in cells]
    nonempty = [info for info in infos if info["kind"] != "empty"]
    if len(nonempty) < 2:
        return None
    if not any(info["kind"] in ("time", "voltage") for info in infos):
        return None
    return infos


def _looks_like_unit_row(cells):
    nonblank = [str(cell).strip() for cell in cells if str(cell).strip()]
    if not nonblank:
        return False
    if any(_parse_number(cell) is not None for cell in nonblank):
        return False
    recognized = sum(_unit_info(cell) is not None for cell in nonblank)
    all_symbolish = all(_unit_symbol_like(cell) for cell in nonblank)
    all_wrapped = all(cell.startswith(("(", "[")) for cell in nonblank)
    return all_symbolish and (recognized > 0 or all_wrapped)


def _resolve_header(infos):
    specs = []
    time_cols = []
    voltage_cols = []
    for index, info in enumerate(infos):
        kind = info["kind"]
        raw = info["raw"]
        unit = info["unit"]
        unit_info = info["unit_info"]
        explicit = info["explicit"]
        spec = {
            "role": None,
            "raw": raw,
            "explicit": explicit,
            "unit": unit,
            "scale": 1.0,
        }
        if kind == "empty":
            if index == 0:
                spec["role"] = "index"
                specs.append(spec)
                continue
            raise ValueError(f"Unnamed column header at column {index + 1}.")
        if kind == "index":
            spec["role"] = "index"
        elif kind == "unit":
            if unit_info is None:
                raise ValueError(f"Unsupported unit '{unit}' in column header '{raw}'.")
            spec["scale"] = unit_info[1]
            spec["unit"] = unit_info[2]
            if unit_info[0] == "time":
                spec["role"] = "time"
                time_cols.append(index)
            else:
                spec["role"] = "voltage"
                voltage_cols.append(index)
        elif kind == "time":
            if explicit:
                if unit_info is None:
                    raise ValueError(f"Unsupported unit '{unit}' in column header '{raw}'.")
                if unit_info[0] != "time":
                    raise ValueError(f"Incompatible unit '{unit}' for time column '{raw}'.")
                spec["scale"] = unit_info[1]
                spec["unit"] = unit_info[2]
            else:
                spec["unit"] = "s"
            spec["role"] = "time"
            time_cols.append(index)
        elif kind == "voltage":
            if explicit:
                if unit_info is None:
                    raise ValueError(f"Unsupported unit '{unit}' in column header '{raw}'.")
                if unit_info[0] != "voltage":
                    raise ValueError(f"Incompatible unit '{unit}' for voltage column '{raw}'.")
                spec["scale"] = unit_info[1]
                spec["unit"] = unit_info[2]
            else:
                spec["unit"] = "V"
            spec["role"] = "voltage"
            voltage_cols.append(index)
        else:
            if explicit and unit_info is None:
                raise ValueError(f"Unsupported unit '{unit}' in column header '{raw}'.")
            raise ValueError(f"Unsupported or unrecognized column header '{raw}'.")
        specs.append(spec)
    if not time_cols:
        raise ValueError("CSV header must include a time column (for example 'Time (s)').")
    if len(time_cols) > 1:
        names = ", ".join(infos[index]["raw"] for index in time_cols)
        raise ValueError(f"Multiple time columns are not supported: {names}.")
    if not voltage_cols:
        raise ValueError("CSV header must include a voltage column (for example 'Voltage (V)').")
    if len(voltage_cols) > 1:
        names = ", ".join(infos[index]["raw"] for index in voltage_cols)
        raise ValueError(
            f"Multiple voltage channels are not supported: {names}; export a single channel."
        )
    return {
        "specs": specs,
        "width": len(infos),
        "time_idx": time_cols[0],
        "voltage_idx": voltage_cols[0],
        "time_scale": specs[time_cols[0]]["scale"],
        "voltage_scale": specs[voltage_cols[0]]["scale"],
        "time_label": infos[time_cols[0]]["raw"],
        "voltage_label": infos[voltage_cols[0]]["raw"],
    }


def _apply_unit_row(header, cells):
    if len(cells) > header["width"]:
        raise ValueError("Unit row has more columns than the CSV header.")
    for index, cell in enumerate(cells):
        token = str(cell).strip()
        if not token:
            continue
        spec = header["specs"][index]
        info = _unit_info(token)
        role = spec["role"]
        if role == "index":
            raise ValueError(f"Unexpected unit '{token}' for index column.")
        if role == "time":
            if info is None:
                raise ValueError(f"Unsupported unit '{token}' in time column.")
            if info[0] != "time":
                raise ValueError(f"Incompatible unit '{token}' for time column.")
            if spec["explicit"] and spec["scale"] != info[1]:
                raise ValueError(
                    f"Incompatible time units: header '{spec['unit']}' conflicts with "
                    f"unit row '{token}'."
                )
            spec["scale"] = info[1]
            spec["unit"] = info[2]
            spec["explicit"] = True
            header["time_scale"] = info[1]
        elif role == "voltage":
            if info is None:
                raise ValueError(f"Unsupported unit '{token}' in voltage column.")
            if info[0] != "voltage":
                raise ValueError(f"Incompatible unit '{token}' for voltage column.")
            if spec["explicit"] and spec["scale"] != info[1]:
                raise ValueError(
                    f"Incompatible voltage units: header '{spec['unit']}' conflicts with "
                    f"unit row '{token}'."
                )
            spec["scale"] = info[1]
            spec["unit"] = info[2]
            spec["explicit"] = True
            header["voltage_scale"] = info[1]
        else:
            raise ValueError(f"Unsupported unit '{token}' in column {index + 1}.")


def _decode_csv(raw):
    if isinstance(raw, str):
        text = raw
    elif isinstance(raw, (bytes, bytearray, memoryview)):
        data = bytes(raw)
        if data.startswith(b"\xef\xbb\xbf"):
            try:
                text = data[3:].decode("utf-8")
            except UnicodeDecodeError:
                text = data[3:].decode("cp1252", errors="replace")
        elif data.startswith((b"\xff\xfe", b"\xfe\xff")):
            try:
                text = data.decode("utf-16")
            except UnicodeDecodeError:
                text = data.decode("utf-8", errors="replace")
        else:
            try:
                text = data.decode("utf-8-sig")
            except UnicodeDecodeError:
                text = data.decode("cp1252", errors="replace")
    else:
        raise ValueError("CSV input must be bytes.")
    if text.startswith("\ufeff"):
        text = text[1:]
    return text


def _header_cell_hint(cell):
    return _parse_header_cell(cell)["kind"] in ("time", "voltage", "index")


def _detect_delimiter(text):
    lines = []
    for line in StringIO(text):
        if line.strip():
            lines.append(line)
            if len(lines) >= _MAX_PREFIX_LINES:
                break
    best = ","
    best_score = 0.0
    for delimiter in (",", ";", "\t"):
        score = 0.0
        for line in lines:
            try:
                row = next(
                    csv.reader([line], delimiter=delimiter, skipinitialspace=True), []
                )
            except csv.Error:
                continue
            cells = [cell.replace("\ufeff", "").strip() for cell in row]
            while cells and not cells[-1]:
                cells.pop()
            if len(cells) < 2:
                continue
            values = [_parse_number(cell) for cell in cells]
            numeric = sum(value is not None for value in values)
            if numeric >= 2:
                score += 20.0 * numeric / len(cells) + numeric
                if numeric == len(cells):
                    score += 10.0
            elif any(_header_cell_hint(cell) for cell in cells):
                score += 15.0
            elif _looks_like_unit_row(cells):
                score += 8.0
        if score > best_score:
            best_score = score
            best = delimiter
    return best


def _clean_row(row):
    return [str(cell).replace("\ufeff", "").strip() for cell in row]


def _trim_trailing_empty(cells):
    trimmed = list(cells)
    while trimmed and not trimmed[-1]:
        trimmed.pop()
    return trimmed


def _headerless_spec(width):
    specs = [
        {"role": "time", "raw": "", "explicit": False, "unit": "s", "scale": 1.0},
        {"role": "voltage", "raw": "", "explicit": False, "unit": "V", "scale": 1.0},
    ]
    return {
        "specs": specs,
        "width": width,
        "time_idx": 0,
        "voltage_idx": 1,
        "time_scale": 1.0,
        "voltage_scale": 1.0,
        "time_label": "column 1",
        "voltage_label": "column 2",
    }


def _parse_csv_table(text):
    delimiter = _detect_delimiter(text)
    reader = csv.reader(StringIO(text), delimiter=delimiter, skipinitialspace=True)
    state = "scan"
    header = None
    pending = []
    times = []
    volts = []
    block_marker = False
    scanned = 0
    try:
        for row in reader:
            scanned += 1
            if scanned > _MAX_ROWS:
                raise ValueError("CSV has too many rows; use at most 300,000 samples.")
            cells = _clean_row(row)
            if not any(cells):
                continue
            cells = _trim_trailing_empty(cells)
            if not cells:
                continue
            values = [_parse_number(cell) for cell in cells]
            numeric = sum(value is not None for value in values)

            if state == "scan":
                if numeric >= 2:
                    pending.append((cells, values))
                    if len(pending) >= 32:
                        first_cells = pending[0][0]
                        if len(first_cells) != 2:
                            raise ValueError(
                                f"Headerless CSV with {len(first_cells)} columns is ambiguous; "
                                "add a header with explicit time and voltage columns."
                            )
                        header = _headerless_spec(2)
                        state = "data"
                        for pending_cells, pending_values in pending:
                            if len(pending_cells) != header["width"]:
                                continue
                            t_raw = pending_values[header["time_idx"]]
                            v_raw = pending_values[header["voltage_idx"]]
                            if t_raw is None or v_raw is None:
                                continue
                            times.append(t_raw * header["time_scale"])
                            volts.append(v_raw * header["voltage_scale"])
                            if len(times) > _MAX_SAMPLES:
                                raise ValueError("Use at most 300,000 samples.")
                        pending.clear()
                    continue
                if numeric == 0:
                    infos = _classify_header_row(cells, values)
                    if infos is not None:
                        header = _resolve_header(infos)
                        pending.clear()
                        state = "after_header"
                continue

            if state == "after_header":
                if numeric == 0 and _looks_like_unit_row(cells):
                    if len(cells) > header["width"]:
                        raise ValueError("Unit row has more columns than the CSV header.")
                    _apply_unit_row(header, cells)
                    state = "data"
                    continue
                state = "data"

            if block_marker:
                if numeric > 0:
                    raise ValueError(
                        "Multiple acquisition blocks are not supported; export a single capture."
                    )
                continue

            if numeric == 0:
                if _classify_header_row(cells, values) is not None or _looks_like_unit_row(
                    cells
                ):
                    if times:
                        block_marker = True
                continue

            if len(cells) != header["width"]:
                continue
            t_raw = values[header["time_idx"]]
            v_raw = values[header["voltage_idx"]]
            if t_raw is None or v_raw is None:
                continue
            times.append(t_raw * header["time_scale"])
            volts.append(v_raw * header["voltage_scale"])
            if len(times) > _MAX_SAMPLES:
                raise ValueError("Use at most 300,000 samples.")
    except csv.Error as error:
        raise ValueError(f"Malformed CSV input: {error}") from error

    if len(times) < 32:
        raise ValueError("CSV needs at least 32 numeric time,voltage rows.")
    t = np.asarray(times, dtype=float)
    y = np.asarray(volts, dtype=float)
    if (
        not np.isfinite([t, y]).all()
        or not np.all(np.diff(t) > 0)
        or t[-1] - t[0] < 1e-10
        or np.max(abs(y)) > 1e7
    ):
        raise ValueError("Use finite volts and strictly increasing time in seconds.")
    return t, y


def read_csv(raw):
    text = _decode_csv(raw)
    t, y = _parse_csv_table(text)
    x = np.linspace(0, t[-1] - t[0], min(65536, len(t)))
    return x, np.interp(x, t - t[0], y)


def _harmonic_basis(t, frequency, harmonics):
    w = 2 * np.pi * frequency * t
    columns = [np.ones(len(t))]
    for k in range(1, harmonics + 1):
        columns.extend([np.sin(k * w), np.cos(k * w)])
    return np.column_stack(columns)


def metrics(t, y):
    t = np.asarray(t, dtype=float)
    y = np.asarray(y, dtype=float)
    if len(t) < 2 or len(y) != len(t):
        raise ValueError("Provide matching time and voltage arrays with at least two samples.")
    dt = (t[-1] - t[0]) / (len(t) - 1)
    if not np.isfinite(dt) or dt <= 0:
        raise ValueError("Time samples must be finite and strictly increasing.")
    t = t - t[0]
    vpp = float(np.ptp(y))
    result = {
        "vpp": vpp,
        "rms": float(np.sqrt(np.mean(y * y))),
        "offset": float(y.mean()),
        "frequency": None,
        "phase": None,
        "thd": None,
        "noise": None,
    }
    if vpp < 1e-9:
        return result
    spectrum = abs(np.fft.rfft((y - y.mean()) * np.hanning(len(t))))
    idx = np.argmax(spectrum[1:]) + 1
    if idx < 2 or idx > len(t) // 4:
        return result
    df = 1 / (len(t) * dt)
    guess = idx * df
    # Fit the frequency on a bounded subset so long CSV captures stay responsive.
    # Large cycle counts can safely use the start of the capture; low cycle counts
    # are decimated while preserving the full duration.
    if len(t) > 4096:
        cycles = guess * t[-1]
        if cycles >= 12:
            fit_t, fit_y = t[:4096], y[:4096]
        else:
            stride = math.ceil(len(t) / 4096)
            fit_t, fit_y = t[::stride], y[::stride]
    else:
        fit_t, fit_y = t, y
    fit_dt = (fit_t[-1] - fit_t[0]) / max(1, len(fit_t) - 1)
    fit_harmonics = max(1, min(5, int(0.45 / max(fit_dt * guess, 1e-18))))

    def score(f):
        mat = _harmonic_basis(fit_t, f, fit_harmonics)
        a = np.linalg.lstsq(mat, fit_y, rcond=None)[0]
        return float(np.mean((mat @ a - fit_y) ** 2))

    lower = max(1e-12, (idx - 1.0) * df)
    upper = (idx + 1.0) * df
    if cycles < 12 if len(t) > 4096 else (guess * t[-1] < 12):
        # Few cycles: widen the search so the Hann-leaked peak cannot trap the fit.
        lower = max(1e-12, (idx - 2.0) * df)
        upper = (idx + 2.0) * df
    f = float(minimize_scalar(score, bounds=(lower, upper), method="bounded").x)
    harmonics = max(1, min(10, int(0.49 / dt / f)))
    mat = _harmonic_basis(t, f, harmonics)
    a = np.linalg.lstsq(mat, y, rcond=None)[0]
    result.update(
        frequency=f,
        period=1.0 / f,
        phase=math.degrees(math.atan2(a[2], a[1])),
        thd=100 * float(np.linalg.norm(a[3:]) / max(1e-12, np.linalg.norm(a[1:3]))),
        noise=float(np.sqrt(np.mean((y - mat @ a) ** 2))),
    )
    return result


ADVICE = {
    "Clipping": [
        "Check the peaks against the supply rails.",
        "Reduce the source amplitude, then check the bias point.",
    ],
    "DC offset": [
        "Check the scope coupling and the ground marker.",
        "Measure the DC bias before reconnecting the input.",
    ],
    "Excess noise": [
        "Shorten the probe ground lead.",
        "Compare with bandwidth limiting enabled.",
    ],
    "Distortion": [
        "Check device orientation and bias.",
        "Inspect the output at a lower drive level.",
    ],
    "Wrong frequency": [
        "Confirm generator units and time per division.",
        "Capture at least four full cycles.",
    ],
    "Amplitude mismatch": [
        "Match the probe attenuation to the channel setting.",
        "Check the source load setting and component values.",
    ],
    "Normal": ["Compare the measured and predicted values in the table."],
    "Uncertain": [
        "Review the channel scale and trigger.",
        "Capture at least four periods as CSV.",
    ],
}


def diagnose(m, ref, y=None):
    amp = max(ref["vpp"], 0.001)
    f = m.get("frequency")
    if f and abs(f / ref.get("signal_hz", ref["frequency"]) - 1) > 0.08:
        return "Wrong frequency"
    if m.get("offset") is not None and abs(m["offset"] - ref["offset"]) > max(0.08 * amp, 0.03):
        return "DC offset"
    if (m.get("noise") or 0) > 0.03 * amp:
        return "Excess noise"
    if (m.get("thd") or 0) > 6:
        wave = np.array(ref["wave"])
        base = wave[:, 1]
        if y is not None:
            y = np.asarray(y, dtype=float)
            noise = float(m.get("noise") or 0.0)
            tol = max(amp * 0.012, 2.5 * noise)

            def flat_fraction(values, high, atol):
                edge = float(np.max(values) if high else np.min(values))
                return float(np.mean(np.abs(values - edge) <= atol))

            for high in (True, False):
                ref_flat = flat_fraction(base, high, max(amp * 0.012, tol))
                y_flat = flat_fraction(y, high, tol)
                if y_flat > 0.13 and y_flat > ref_flat * 1.8 + 0.04:
                    return "Clipping"
        if (metrics(wave[:, 0], base)["thd"] or 0) + 5 < m["thd"]:
            return "Distortion"
    if m.get("vpp") is not None and abs(m["vpp"] - ref["vpp"]) > amp * 0.13:
        return "Amplitude mismatch"
    return "Normal" if f and m.get("vpp") is not None else "Uncertain"


def analyze(t, y, ref, known_zero=True):
    m = metrics(t, y)
    if not known_zero:
        m["offset"] = m["rms"] = None
    model = None
    if known_zero and ref["vpp"] > 1e-4 and (metrics(*np.array(ref["wave"]).T)["thd"] or 0) < 5:
        try:
            from .classifier import classify

            model = classify(t, y, ref)
        except (ImportError, OSError):
            pass
    label = diagnose(m, ref, y)
    if (
        model
        and label in ("Normal", "Distortion", "Amplitude mismatch")
        and model["label"] in ("Clipping", "Distortion", "Excess noise")
        and model["confidence"] > 0.95
        and (m["thd"] or 0) > 3
    ):
        label = model["label"]
    n = min(len(t), max(1, np.searchsorted(t, 4 / ref["frequency"]) + 1))
    ix = np.linspace(0, n - 1, min(n, 1024), dtype=int)
    return {
        "metrics": m,
        "label": label,
        "advice": ADVICE[label],
        "model": model,
        "wave": np.column_stack([t[ix], y[ix]]).tolist(),
    }


def trace(raw, options):
    from .trace import trace_image

    return trace_image(raw, options)[:3]
