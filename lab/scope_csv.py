"""Multi-channel oscilloscope CSV import with explicit channel selection.

The single-channel :func:`lab.signals.read_csv` contract is intentionally left
unchanged.  This module parses files that contain several voltage channels on a
shared time axis, channels with their own time columns, or explicitly labelled
one-channel acquisition blocks.  Units are only taken from headers/unit rows;
values are never used to guess a unit.

Typical use::

    from lab import scope_csv

    data = scope_csv.parse_channels(raw)
    print(data.names)
    pair = data.select_pair("CH1", "CH2")
    t_in, v_in = pair.input.time, pair.input.voltage
    t_out, v_out = pair.output.time, pair.output.voltage

Or in one call::

    pair = scope_csv.read_channel_pair(raw, "Input", "Output")
"""

from __future__ import annotations

import csv as _csv
import re
from dataclasses import dataclass, field
from io import StringIO

import numpy as np

from . import signals as _sig

_CHANNEL_TAG_RE = re.compile(
    r"(?:channel|chan|kanal|ch)[\s_-]*0*(\d+)", re.IGNORECASE
)
_NAMED_TAG_RE = re.compile(r"(?:^|[\s_({\[])(input|output|vin|vout|v_in|v_out)(?=$|[\s_)}\].])")
_KEY_SEPARATORS = re.compile(r"[\s_-]+")


def _compact(text):
    return _KEY_SEPARATORS.sub("", str(text).strip().casefold())


def _channel_key(label):
    """Canonical channel identifier used for duplicate checks and aliases."""
    raw = re.sub(r"\s+", " ", str(label).strip())
    norm = raw.casefold()
    match = _CHANNEL_TAG_RE.fullmatch(norm.replace(" ", ""))
    if match is None:
        match = _CHANNEL_TAG_RE.fullmatch(norm)
    if match is not None:
        return f"ch{int(match.group(1))}"
    compact = _compact(norm)
    if compact:
        return compact
    return norm


def _selector_key(selector):
    text = re.sub(r"\s+", " ", str(selector).strip()).casefold()
    match = _CHANNEL_TAG_RE.fullmatch(text.replace(" ", ""))
    if match is None:
        match = _CHANNEL_TAG_RE.fullmatch(text)
    if match is not None:
        return f"ch{int(match.group(1))}"
    return _compact(text)


def _header_time_tag(raw, base):
    """Extract an axis association tag such as 'ch1' or 'input' from a time header."""
    for text in (str(raw), str(base)):
        match = _CHANNEL_TAG_RE.search(text)
        if match:
            return f"ch{int(match.group(1))}"
    lowered = f" {str(raw).casefold()} {str(base).casefold()} "
    lowered = lowered.replace("_", " ").replace("-", " ")
    match = _NAMED_TAG_RE.search(lowered)
    if match:
        return _compact(match.group(1))
    # Remove the time word and look for an explicit channel number.
    cleaned = str(base).casefold()
    cleaned = re.sub(
        r"(?:^|[\s_-])(?:timestamp|time_stamp|time|zaman|t)(?=$|[\s_-])", " ", cleaned
    )
    cleaned = re.sub(r"[\s_-]+", "", cleaned)
    if cleaned.isdigit():
        return f"ch{int(cleaned)}"
    # Parenthesised tags such as Time (1) are also explicit axis labels.
    for segment in re.findall(r"[\(\[\{]([^)\]\}]+)[\)\]\}]", str(raw)):
        token = _compact(segment)
        if token.isdigit():
            return f"ch{int(token)}"
        if _CHANNEL_TAG_RE.fullmatch(token):
            return _channel_key(segment)
        if token in {"input", "output", "vin", "vout"}:
            return token
    return None


def _parse_header(cells, infos):
    specs = []
    time_specs = []
    voltage_specs = []
    time_indices = []
    voltage_indices = []
    for index, info in enumerate(infos):
        raw = info["raw"]
        kind = info["kind"]
        unit = info["unit"]
        unit_info = info["unit_info"]
        explicit = info["explicit"]
        spec = {
            "role": None,
            "raw": raw,
            "col": index,
            "explicit": explicit,
            "unit": unit,
            "scale": 1.0,
            "pending_tag": None,
            "base": info.get("base", ""),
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
            spec["explicit"] = True
            if unit_info[0] == "time":
                spec["role"] = "time"
                time_specs.append(spec)
                time_indices.append(index)
            else:
                spec["role"] = "voltage"
                voltage_specs.append(spec)
                voltage_indices.append(index)
        elif kind in ("time", "voltage"):
            if explicit:
                if unit_info is None:
                    if kind == "time":
                        # May be an axis tag such as Time (CH1); validate below.
                        spec["pending_tag"] = unit
                        spec["explicit"] = False
                        spec["unit"] = "s"
                    else:
                        raise ValueError(f"Unsupported unit '{unit}' in column header '{raw}'.")
                else:
                    if unit_info[0] != kind:
                        label = "time" if kind == "time" else "voltage"
                        raise ValueError(
                            f"Incompatible unit '{unit}' for {label} column '{raw}'."
                        )
                    spec["scale"] = unit_info[1]
                    spec["unit"] = unit_info[2]
            else:
                spec["unit"] = "s" if kind == "time" else "V"
            spec["role"] = kind
            if kind == "time":
                time_specs.append(spec)
                time_indices.append(index)
            else:
                voltage_specs.append(spec)
                voltage_indices.append(index)
        else:
            if explicit and unit_info is None:
                raise ValueError(f"Unsupported unit '{unit}' in column header '{raw}'.")
            raise ValueError(f"Unsupported or unrecognized column header '{raw}'.")
        specs.append(spec)

    if not time_specs:
        raise ValueError("CSV header must include a time column (for example 'Time (s)').")
    if not voltage_specs:
        raise ValueError("CSV header must include at least one voltage channel (for example 'CH1 (V)').")

    channels = []
    seen_keys = {}
    for spec, index in zip(voltage_specs, voltage_indices, strict=True):
        base = spec["base"].strip() or spec["raw"].strip()
        name = re.sub(r"\s+", " ", base)
        key = _channel_key(name)
        if not key:
            raise ValueError(f"Unsupported or unrecognized channel header '{spec['raw']}'.")
        if key in seen_keys:
            raise ValueError(
                f"Duplicate or ambiguous channel label '{name}' "
                f"(matches '{seen_keys[key]}' and '{spec['raw']}')."
            )
        seen_keys[key] = spec["raw"]
        channels.append(
            {
                "name": name,
                "label": spec["raw"],
                "key": key,
                "voltage_idx": index,
                "voltage_spec": spec,
            }
        )

    if len(time_specs) == 1:
        time_index = time_indices[0]
        shared_time = True
        for channel in channels:
            channel["time_idx"] = time_index
            channel["time_spec"] = time_specs[0]
            channel["axis_group"] = 0
    else:
        shared_time = False
        tags = [_header_time_tag(spec["raw"], spec["base"]) for spec in time_specs]
        mapping = {}
        direct_ok = all(tag is not None for tag in tags)
        if direct_ok:
            by_key = {channel["key"]: pos for pos, channel in enumerate(channels)}
            used = set()
            for time_pos, tag in enumerate(tags):
                channel_pos = by_key.get(tag)
                if channel_pos is None or channel_pos in used:
                    direct_ok = False
                    break
                mapping[channel_pos] = time_pos
                used.add(channel_pos)
            if direct_ok and len(mapping) != len(channels):
                direct_ok = False
        if not direct_ok:
            if len(time_specs) != len(channels):
                raise ValueError(
                    "Multiple time columns could not be associated with channels; "
                    "label them explicitly (for example 'Time 1 (ms)' / 'Time 2 (ms)' "
                    "or 'CH1 Time (ms)' / 'CH2 Time (ms)')."
                )
            mapping = {pos: pos for pos in range(len(channels))}
        for channel_pos, channel in enumerate(channels):
            time_pos = mapping[channel_pos]
            channel["time_idx"] = time_indices[time_pos]
            channel["time_spec"] = time_specs[time_pos]
            channel["axis_group"] = time_pos

    # Validate deferred parenthesised time-column tags (e.g. Time (CH1)).
    channel_keys = {channel["key"] for channel in channels}
    channel_names = {_compact(channel["name"]) for channel in channels}
    channel_names |= {_compact(channel["label"]) for channel in channels}
    for spec in time_specs:
        pending = spec.get("pending_tag")
        if not pending:
            continue
        key = _selector_key(pending)
        if key not in channel_keys and key not in channel_names:
            raise ValueError(
                f"Unsupported unit '{pending}' in column header '{spec['raw']}'."
            )

    width = len(infos)
    for channel in channels:
        channel["time_spec"] = specs[channel["time_idx"]]
        channel["voltage_spec"] = specs[channel["voltage_idx"]]
    return {
        "specs": specs,
        "width": width,
        "shared_time": shared_time,
        "channels": channels,
        "time_specs": time_specs,
        "voltage_specs": voltage_specs,
    }


def _apply_unit_row(layout, cells):
    if len(cells) > layout["width"]:
        raise ValueError("Unit row has more columns than the CSV header.")
    for index, cell in enumerate(cells):
        token = str(cell).strip()
        if not token:
            continue
        spec = layout["specs"][index]
        info = _sig._unit_info(token)
        role = spec["role"]
        if role == "index":
            raise ValueError(f"Unexpected unit '{token}' for index column.")
        if role not in ("time", "voltage"):
            raise ValueError(f"Unsupported unit '{token}' in column {index + 1}.")
        if info is None:
            raise ValueError(f"Unsupported unit '{token}' in {role} column.")
        if info[0] != role:
            raise ValueError(f"Incompatible unit '{token}' for {role} column '{spec['raw']}'.")
        if spec["explicit"] and spec["scale"] != info[1]:
            raise ValueError(
                f"Incompatible {role} units: header '{spec['unit']}' conflicts with "
                f"unit row '{token}'."
            )
        spec["scale"] = info[1]
        spec["unit"] = info[2]
        spec["explicit"] = True


def _headerless_layout():
    specs = [
        {"role": "time", "raw": "", "col": 0, "explicit": False, "unit": "s", "scale": 1.0, "pending_tag": None, "base": ""},
        {"role": "voltage", "raw": "", "col": 1, "explicit": False, "unit": "V", "scale": 1.0, "pending_tag": None, "base": ""},
    ]
    channel = {
        "name": "CH1",
        "label": "column 2",
        "key": "ch1",
        "voltage_idx": 1,
        "voltage_spec": specs[1],
        "time_idx": 0,
        "time_spec": specs[0],
        "axis_group": 0,
    }
    return {
        "specs": specs,
        "width": 2,
        "shared_time": True,
        "channels": [channel],
        "time_specs": [specs[0]],
        "voltage_specs": [specs[1]],
    }


@dataclass(frozen=True)
class ScopeChannel:
    """One parsed voltage channel in SI units (seconds and volts)."""

    name: str
    label: str
    time: np.ndarray
    voltage: np.ndarray
    time_unit: str
    voltage_unit: str
    time_scale: float
    voltage_scale: float
    time_column: int
    voltage_column: int

    @property
    def t(self):
        return self.time

    @property
    def v(self):
        return self.voltage

    @property
    def values(self):
        return self.voltage

    def to_dict(self):
        return {
            "name": self.name,
            "label": self.label,
            "samples": int(len(self.time)),
            "duration_s": float(self.time[-1] - self.time[0]) if len(self.time) else 0.0,
            "time_unit": self.time_unit,
            "voltage_unit": self.voltage_unit,
            "time_scale": self.time_scale,
            "voltage_scale": self.voltage_scale,
            "time_column": self.time_column,
            "voltage_column": self.voltage_column,
        }


@dataclass(frozen=True)
class ChannelPair:
    """Explicitly selected input/output pair."""

    input: ScopeChannel
    output: ScopeChannel
    shared_time: bool

    def arrays(self):
        return self.input.time, self.input.voltage, self.output.time, self.output.voltage


@dataclass
class ScopeDataset:
    channels: dict[str, ScopeChannel]
    shared_time: bool
    delimiter: str
    _axis_groups: tuple[int, ...] = field(default=(), repr=False)

    @property
    def names(self):
        return list(self.channels.keys())

    @property
    def time(self):
        """Shared time axis when every channel uses exactly the same time samples."""
        if not self.shared_time or not self.channels:
            return None
        values = list(self.channels.values())
        first = values[0].time
        for channel in values[1:]:
            if len(channel.time) != len(first) or not np.array_equal(channel.time, first):
                return None
        return first

    def resolve_channel(self, selector):
        if isinstance(selector, ScopeChannel):
            if selector.name in self.channels and self.channels[selector.name] is selector:
                return selector
            raise ValueError(f"Channel '{selector.name}' does not belong to this dataset.")
        channels = list(self.channels.values())
        if isinstance(selector, (int, np.integer)):
            index = int(selector)
            if not 0 <= index < len(channels):
                raise ValueError(
                    f"Channel index {index} is out of range; available: {self.names}."
                )
            return channels[index]
        if not isinstance(selector, str) or not selector.strip():
            raise ValueError(f"Provide a channel name; available: {self.names}.")
        text = selector.strip()
        folded = re.sub(r"\s+", " ", text.casefold())
        exact = [
            channel
            for channel in channels
            if folded
            in {
                re.sub(r"\s+", " ", channel.name.casefold()),
                re.sub(r"\s+", " ", channel.label.casefold()),
            }
        ]
        if len(exact) == 1:
            return exact[0]
        if len(exact) > 1:
            names = ", ".join(channel.label for channel in exact)
            raise ValueError(f"Ambiguous channel selector '{selector}': matches {names}.")
        key = _selector_key(text)
        matches = []
        for channel in channels:
            channel_key = _channel_key(channel.name)
            if key == channel_key or key == _compact(channel.name):
                matches.append(channel)
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            names = ", ".join(channel.label for channel in matches)
            raise ValueError(f"Ambiguous channel selector '{selector}': matches {names}.")
        raise ValueError(
            f"Unknown channel '{selector}'. Available channels: {self.names}. "
            "Pass an explicit channel name."
        )

    def select_pair(self, input_channel, output_channel):
        if input_channel is None or output_channel is None:
            raise ValueError(
                "Specify both input_channel and output_channel explicitly. "
                f"Available channels: {self.names}."
            )
        channel_in = self.resolve_channel(input_channel)
        channel_out = self.resolve_channel(output_channel)
        if channel_in.name == channel_out.name:
            raise ValueError("Input and output channels must be different.")
        return ChannelPair(channel_in, channel_out, self.shared_time)

    def to_dict(self):
        return {
            "shared_time": self.shared_time,
            "delimiter": self.delimiter,
            "channels": [channel.to_dict() for channel in self.channels.values()],
        }


def _parse_dataset(text):
    delimiter = _sig._detect_delimiter(text)
    reader = _csv.reader(StringIO(text), delimiter=delimiter, skipinitialspace=True)
    state = "scan"
    pending_rows = []
    active_layout = None
    pending_conflict = None
    channels_data = {}
    seen_keys = set()
    axis_counter = 0
    axis_groups = {}
    scanned = 0

    def attach_axis_ids(layout):
        nonlocal axis_counter
        for time_pos in range(len(layout["time_specs"])):
            axis_groups[(id(layout), time_pos)] = axis_counter
            axis_counter += 1
        for channel in layout["channels"]:
            channel["axis_id"] = axis_groups[(id(layout), channel["axis_group"])]

    def commit_headerless(rows):
        nonlocal active_layout, state
        if not rows:
            return
        first_cells = rows[0][0]
        if len(first_cells) != 2:
            raise ValueError(
                f"Headerless CSV with {len(first_cells)} columns is ambiguous; "
                "add a header with explicit channel names and units."
            )
        active_layout = _headerless_layout()
        attach_axis_ids(active_layout)
        state = "data"
        for cells, values in rows:
            append_row(cells, values)

    def append_row(cells, values):
        if active_layout is None:
            return
        if len(cells) > active_layout["width"]:
            return
        for channel in active_layout["channels"]:
            time_idx = channel["time_idx"]
            voltage_idx = channel["voltage_idx"]
            if time_idx >= len(values) or voltage_idx >= len(values):
                continue
            time_raw = values[time_idx]
            voltage_raw = values[voltage_idx]
            if time_raw is None or voltage_raw is None:
                continue
            key = channel["key"]
            entry = channels_data.get(key)
            if entry is None:
                entry = {
                    "name": channel["name"],
                    "label": channel["label"],
                    "key": key,
                    "time_unit": channel["time_spec"]["unit"],
                    "voltage_unit": channel["voltage_spec"]["unit"],
                    "time_scale": channel["time_spec"]["scale"],
                    "voltage_scale": channel["voltage_spec"]["scale"],
                    "time_column": channel["time_idx"],
                    "voltage_column": channel["voltage_idx"],
                    "axis_id": channel["axis_id"],
                    "time": [],
                    "voltage": [],
                }
                channels_data[key] = entry
            entry["time"].append(time_raw * channel["time_spec"]["scale"])
            entry["voltage"].append(voltage_raw * channel["voltage_spec"]["scale"])
            seen_keys.add(key)

    try:
        for row in reader:
            scanned += 1
            if scanned > _sig._MAX_ROWS:
                raise ValueError("CSV has too many rows; use at most 300,000 samples.")
            cells = _sig._clean_row(row)
            if not any(cells):
                continue
            cells = _sig._trim_trailing_empty(cells)
            if not cells:
                continue
            values = [_sig._parse_number(cell) for cell in cells]
            numeric = sum(value is not None for value in values)

            if state == "scan":
                if numeric >= 2:
                    pending_rows.append((cells, values))
                    if len(pending_rows) >= 32:
                        commit_headerless(pending_rows)
                        pending_rows.clear()
                    continue
                if numeric == 0:
                    infos = _sig._classify_header_row(cells, values)
                    if infos is not None:
                        active_layout = _parse_header(cells, infos)
                        attach_axis_ids(active_layout)
                        pending_rows.clear()
                        state = "after_header"
                continue

            if pending_conflict is not None:
                if numeric > 0:
                    names = ", ".join(pending_conflict)
                    raise ValueError(
                        "Multiple acquisition blocks for the same channel are not supported "
                        f"({names}); each channel may only have one acquisition block."
                    )
                continue

            if numeric == 0:
                if state == "after_header" and _sig._looks_like_unit_row(cells):
                    _apply_unit_row(active_layout, cells)
                    state = "data"
                    continue
                infos = _sig._classify_header_row(cells, values)
                if infos is not None:
                    new_layout = _parse_header(cells, infos)
                    new_keys = [channel["key"] for channel in new_layout["channels"]]
                    overlap = sorted(set(new_keys) & seen_keys)
                    if overlap:
                        pending_conflict = overlap
                    else:
                        attach_axis_ids(new_layout)
                        active_layout = new_layout
                        state = "after_header"
                    continue
                if _sig._looks_like_unit_row(cells) and seen_keys:
                    pending_conflict = sorted(seen_keys)
                    continue
                continue

            if state == "after_header":
                state = "data"
            append_row(cells, values)
    except _csv.Error as error:
        raise ValueError(f"Malformed CSV input: {error}") from error

    if state == "scan" and pending_rows:
        commit_headerless(pending_rows)
        pending_rows.clear()

    if pending_conflict is not None and not channels_data:
        names = ", ".join(pending_conflict)
        raise ValueError(f"Duplicate acquisition block for channel(s): {names}.")
    if not channels_data:
        raise ValueError("CSV has no numeric time and voltage rows for the declared channels.")

    channels = {}
    for key, entry in channels_data.items():
        t = np.asarray(entry["time"], dtype=float)
        y = np.asarray(entry["voltage"], dtype=float)
        if (
            len(t) == 0
            or not np.isfinite([t, y]).all()
            or not np.all(np.diff(t) > 0)
            or t[-1] - t[0] < 1e-10
            or np.max(abs(y)) > 1e7
        ):
            raise ValueError(
                f"Channel '{entry['name']}': use finite volts and strictly increasing "
                "time in seconds."
            )
        channels[entry["name"]] = ScopeChannel(
            name=entry["name"],
            label=entry["label"],
            time=t,
            voltage=y,
            time_unit=entry["time_unit"],
            voltage_unit=entry["voltage_unit"],
            time_scale=entry["time_scale"],
            voltage_scale=entry["voltage_scale"],
            time_column=entry["time_column"],
            voltage_column=entry["voltage_column"],
        )
    used_axes = tuple(dict.fromkeys(entry["axis_id"] for entry in channels_data.values()))
    return ScopeDataset(
        channels=channels,
        shared_time=len(used_axes) == 1,
        delimiter=delimiter,
        _axis_groups=used_axes,
    )


def parse_channels(raw):
    """Parse a multi-channel CSV into a :class:`ScopeDataset` (SI units)."""
    text = _sig._decode_csv(raw)
    return _parse_dataset(text)


read_channels = parse_channels


def read_channel(raw, channel=None):
    """Parse *raw* and return one explicitly selected :class:`ScopeChannel`."""
    if channel is None:
        raise ValueError("Specify a channel name explicitly.")
    return parse_channels(raw).resolve_channel(channel)


def read_channel_pair(raw, input_channel=None, output_channel=None):
    """Parse *raw* and select input/output channels explicitly.

    Ambiguous or missing selectors raise ``ValueError``; no channel is chosen
    automatically when more than one channel exists.
    """
    dataset = parse_channels(raw)
    return dataset.select_pair(input_channel, output_channel)


select_channels = read_channel_pair


def channel_names(raw):
    """Return the ordered channel names found in *raw*."""
    dataset = raw if isinstance(raw, ScopeDataset) else parse_channels(raw)
    return dataset.names


def list_channels(raw):
    """Return JSON-friendly metadata for all channels in *raw*."""
    dataset = raw if isinstance(raw, ScopeDataset) else parse_channels(raw)
    return dataset.to_dict()["channels"]
