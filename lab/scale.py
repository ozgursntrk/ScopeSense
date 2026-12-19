"""Transcribe quantities with literal units and convert to SI in code."""

import math
import re

from PIL import Image

FACTORS = {"": 1, "n": 1e-9, "u": 1e-6, "m": 1e-3, "k": 1e3, "M": 1e6}
TYPES = {"vdiv": "V", "sdiv": "s", "vpp": "V", "frequency": "Hz", "offset": "V", "rms": "V"}


def parse_quantity(value, unit):
    if not isinstance(value, str):
        return None
    text = (
        value.replace("μ", "u")
        .replace("µ", "u")
        .replace("−", "-")
        .replace(",", ".")
        .replace(" ", "")
    )
    if unit == "s":
        text = text.replace("uS", "us").replace("mS", "ms")
    if unit == "V" and text.endswith("U"):
        text = text[:-1] + "V"
    m = re.fullmatch(r"([-+]?[0-9]*\.?[0-9]+)([numkKM]?)(" + unit + r")(?:pp|rms)?(?:/div)?", text)
    if not m:
        return None
    mult = m[2].replace("K", "k")
    if (unit == "Hz" and mult == "m") or (unit != "Hz" and mult in ("M", "k")):
        return None
    result = float(m[1]) * FACTORS[mult]
    return float(f"{result:.9g}") if math.isfinite(result) else None


def read_labels(screen):
    from .assistant import local

    pic = Image.fromarray(screen.panel)
    width, height = pic.size
    pic = pic.resize((960, round(960 * height / width)))
    w, h = pic.size
    bottom = pic.crop((0, round(h * 0.835), w, h))
    images = [pic, bottom]
    if screen.style == "side-menu":
        images.append(pic.crop((int(w * 0.798), 0, w, h)))
    schema = True
    if screen.style == "split-spectrum":
        keys = [
            "ch1_scale",
            "ch2_scale",
            "timebase",
            "ch1_vpp",
            "ch2_vpp",
            "frequency",
            "rms",
            "offset",
        ]
        schema = {
            "type": "object",
            "properties": {k: {"type": ["string", "null"], "maxLength": 18} for k in keys},
            "required": keys,
        }
        images.append(pic.crop((0, 0, w, int(h * 0.105))))
    prompt = """Transcribe this oscilloscope literally. First image is the screen. Additional close-ups show instrument settings and readings. Do not estimate from the trace or convert units. Include the printed SI prefix and unit in each string, use u for micro. A number with no printed unit is null. Use null for hidden or unknown values. Return exactly one JSON object with these string or null fields:
ch1_scale = yellow CH1 volts per division at BOTTOM LEFT,
ch2_scale = cyan CH2 volts per division at bottom,
timebase = main horizontal seconds per division (M or H, NOT delay, position or trigger),
ch1_vpp = peak to peak reading marked Vpp for channel 1 (not Vmax),
ch2_vpp = Vpp for channel 2,
frequency = channel 1 frequency counter with Hz/kHz/MHz,
rms = channel 1 RMS if printed,
offset = channel 1 Vavg if printed.
Use exact instrument text, no comments or extra levels."""
    try:
        result = local(prompt, images, schema)
    except ValueError:
        if screen.style != "wide":
            raise
        keys = [
            "ch1_scale",
            "ch2_scale",
            "timebase",
            "ch1_vpp",
            "ch2_vpp",
            "frequency",
            "rms",
            "offset",
        ]
        schema = {
            "type": "object",
            "properties": {k: {"type": ["string", "null"], "maxLength": 18} for k in keys},
            "required": keys,
        }
        images.append(pic.crop((0, 0, w, int(h * 0.105))))
        result = local(prompt, images, schema)
    if not isinstance(result, dict):
        result = {}
    if screen.style == "side-menu" and not {"sdiv", "vdiv"} <= scales(result).keys():
        details = local(
            """Read only the bottom strip of this oscilloscope. Return JSON strings ch1_scale, ch2_scale, timebase. Look for the two voltage settings (V or mV per div) and the horizontal scale (us or ms per div). Copy each number and unit exactly. The symbol u stands for micro. Ignore sample rate (MSa/s). Return null if absent.""",
            [bottom.resize((1440, bottom.height * 3 // 2))],
            True,
        )
        if isinstance(details, dict):
            for key, name in [("vdiv", "ch1_scale"), ("vdiv2", "ch2_scale"), ("sdiv", "timebase")]:
                if key not in scales(result) and key in scales(details):
                    result[name] = details[name]
    return result


def scales(d):
    if not isinstance(d, dict):
        return {}
    bindings = {
        "vdiv": "ch1_scale",
        "vdiv2": "ch2_scale",
        "vpp": "ch1_vpp",
        "vpp2": "ch2_vpp",
        "sdiv": "timebase",
        "frequency": "frequency",
        "rms": "rms",
        "offset": "offset",
    }
    result = {}
    for name, field in bindings.items():
        v = parse_quantity(d.get(field), TYPES[name.rstrip("2")])
        if v is not None and (name == "offset" or v > 0):
            if name == "sdiv" and not 1e-10 <= v <= 100:
                continue
            if name.startswith("vdiv") and not 1e-5 <= v <= 500:
                continue
            result[name] = v
    return result
