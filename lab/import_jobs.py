"""Short-lived teacher-owned jobs with disk-backed result caching to avoid redundant API calls."""

import json
import logging
import os
import secrets
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path

from django.conf import settings

from .handout import import_handout
from .local_import import local_handout

_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="handout")
_LOCK = threading.RLock()
_JOBS = {}
TTL = 600
DISK_TTL = 24 * 3600
# Kept for compatibility with existing payload/tests; graph-view and cache
# validation changes invalidate old entries through CACHE_REVISION below.
CACHE_VERSION = "v6"
CACHE_REVISION = "v8"
CACHE_KEY_VERSION = f"{CACHE_VERSION}.{CACHE_REVISION}"
DISK_CACHE = None  # None = auto (enabled in server, disabled under manage.py test)


def _disk_cache_enabled():
    if DISK_CACHE is not None:
        return bool(DISK_CACHE)
    return "test" not in sys.argv


def _cache_file(digest_key):
    folder = Path(settings.DATA) / "import_cache"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / (digest_key + ".json")


def _valid_cached_result(data):
    """Validate the minimal result envelope before trusting cached data."""
    if not isinstance(data, dict):
        return False
    circuits = data.get("circuits")
    if not isinstance(circuits, list):
        return False
    for item in circuits:
        if not isinstance(item, dict):
            return False
        if "netlist" in item and not isinstance(item.get("netlist"), (str, list)):
            return False
        if "config" in item and not isinstance(item.get("config"), dict):
            return False
        if item.get("input") is not None and not isinstance(item.get("input"), dict):
            return False
    steps = data.get("steps")
    if steps is not None and not isinstance(steps, list):
        return False
    return True


def _refresh_cached_drawings(data):
    """Re-render SVGs/graph views and re-evaluate incomplete drafts locally.

    Cached graph-aware drafts are re-audited against their current netlist so
    stale reconstructed views and pin data are never shown.  Legacy drafts
    without a graph keep their netlist-driven SVG fallback.  Manual edits
    stored on an item (netlist, config, values, original_wiring) are preserved
    while derived drawings/warnings are refreshed.
    """
    if not isinstance(data, dict) or not isinstance(data.get("circuits"), list):
        return data
    from .handout import _apply_graph_views, _render_netlist_svg, review
    from .schematic import svg as netlist_svg

    def refresh(item):
        if not isinstance(item, dict):
            return item
        has_graph = "graph" in item and item.get("graph") is not None
        input_data = item.get("input") if isinstance(item.get("input"), dict) else None
        if (
            item.get("ok")
            and isinstance(item.get("netlist"), str)
            and item["netlist"].strip()
        ):
            updated = dict(item)
            updated.pop("views", None)
            old_graph_issues = updated.pop("graph_issues", None)
            stale_messages = set()
            if isinstance(old_graph_issues, list):
                for issue in old_graph_issues:
                    if isinstance(issue, dict) and str(issue.get("message") or "").strip():
                        stale_messages.add(str(issue.get("message")))
            old_issues = updated.pop("wiring_issues", None)
            had_old_issues = isinstance(old_issues, list) and bool(old_issues)
            if isinstance(old_issues, list):
                stale_messages.update(
                    str(value) for value in old_issues if isinstance(value, str)
                )
            old_warnings = updated.get("warnings")
            if isinstance(old_warnings, list):
                warnings = [
                    value for value in old_warnings if str(value) not in stale_messages
                ]
            elif isinstance(old_warnings, (tuple, set)):
                warnings = [
                    value for value in old_warnings if str(value) not in stale_messages
                ]
            elif old_warnings in (None, ""):
                warnings = []
            else:
                warnings = [str(old_warnings)]
            issues = []
            try:
                from .experiment_cases import wiring_warnings

                issues = wiring_warnings(item["netlist"])
            except (ValueError, TypeError, KeyError, AttributeError, IndexError):
                issues = []
            if issues:
                updated["check"] = True
                updated["wiring_issues"] = issues
                warnings = list(dict.fromkeys(list(issues) + warnings))
            else:
                updated.pop("wiring_issues", None)
                if had_old_issues and not warnings:
                    updated.pop("check", None)
            updated["warnings"] = warnings
            drawing = ""
            try:
                drawing = netlist_svg(item["netlist"])
            except Exception:
                drawing = ""
            if not drawing:
                drawing = _render_netlist_svg(item["netlist"])
            if drawing:
                updated["svg"] = drawing
            else:
                updated.pop("svg", None)
            if input_data:
                synced_input = dict(input_data)
                synced_input["netlist"] = item["netlist"]
                if isinstance(item.get("config"), dict):
                    synced_input["config"] = item["config"]
                updated["input"] = synced_input
            if has_graph:
                updated = _apply_graph_views(item, updated)
            else:
                updated.pop("views", None)
                updated.pop("graph_issues", None)
                updated.pop("graph", None)
            return updated
        if not item.get("ok") and input_data:
            # Review the latest manual netlist/config on the cached item rather
            # than an older input snapshot.
            merged_input = dict(input_data)
            for field in (
                "title",
                "summary",
                "figure",
                "page",
                "netlist",
                "config",
                "readings",
                "questions",
                "uncertainties",
                "variants",
                "steps",
            ):
                if field in item and item.get(field) is not None:
                    merged_input[field] = item[field]
            if item.get("graph") is not None:
                merged_input["graph"] = item["graph"]
            try:
                refreshed = review(merged_input)
            except Exception:
                refreshed = None
            if isinstance(refreshed, dict):
                if isinstance(item.get("values"), dict) and not isinstance(
                    refreshed.get("values"), dict
                ):
                    refreshed["values"] = item["values"]
                if item.get("original_wiring") and not refreshed.get("original_wiring"):
                    refreshed["original_wiring"] = item["original_wiring"]
                if has_graph and merged_input.get("graph") is None:
                    refreshed = _apply_graph_views(item, refreshed)
                return refreshed
        if has_graph:
            return _apply_graph_views(item, dict(item))
        cleaned = dict(item)
        cleaned.pop("views", None)
        cleaned.pop("graph_issues", None)
        return cleaned

    return {**data, "circuits": [refresh(item) for item in data["circuits"]]}


def _load_disk_cache(digest_key):
    try:
        path = _cache_file(digest_key)
    except OSError:
        return None
    if not path.is_file():
        return None
    try:
        if time.time() - path.stat().st_mtime > DISK_TTL:
            path.unlink(missing_ok=True)
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        if not _valid_cached_result(data):
            path.unlink(missing_ok=True)
            return None
        refreshed = _refresh_cached_drawings(data)
        if not _valid_cached_result(refreshed):
            path.unlink(missing_ok=True)
            return None
        return refreshed
    except (OSError, ValueError, TypeError):
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
        return None
    except Exception:
        logging.getLogger(__name__).exception("Discarding unreadable import cache entry")
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
        return None


def _save_disk_cache(digest_key, data):
    path = None
    temporary = None
    try:
        path = _cache_file(digest_key)
        temporary = path.with_name(
            path.name + "." + secrets.token_hex(6) + ".tmp"
        )
        temporary.write_text(json.dumps(data), encoding="utf-8")
        os.replace(temporary, path)
        temporary = None
    except (OSError, TypeError, ValueError):
        pass
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


def prune():
    now = time.monotonic()
    for key, job in list(_JOBS.items()):
        if job.get("end") and now - job["end"] > TTL:
            del _JOBS[key]


def work(key, raw, provider, digest_key, quality="accurate"):
    def progress(stage):
        with _LOCK:
            if key in _JOBS:
                _JOBS[key]["stage"] = stage

    try:
        progress("Opening document")
        if provider in ("gemini", "openai_compat"):
            data = import_handout(raw, progress, quality=quality, provider=provider)
        else:
            progress("Scanning the document on this computer")
            data = local_handout(
                raw,
                vision=provider == "vision",
                progress=progress,
                reviewed_only=provider == "reviewed",
            )
        pages = data.get("pages")
        if isinstance(pages, list) and pages and all(isinstance(page, str) for page in pages):
            progress("Finding lab instructions for instructor review")
            try:
                from .semantic_bridge import instructor_outline

                data["instruction_review"] = instructor_outline(pages)
            except Exception:
                logging.getLogger(__name__).exception("Optional instruction review failed")
                data.setdefault("warnings", []).append(
                    "Instruction preview unavailable. Check the original handout."
                )
        if _disk_cache_enabled():
            _save_disk_cache(digest_key, data)
        final = {"stage": "Review results", "result": data}
    except ValueError as ex:
        final = {"stage": "Import stopped", "error": str(ex)[:350]}
    except Exception:
        logging.getLogger(__name__).exception("Handout processing failed")
        final = {
            "stage": "Import stopped",
            "error": "Could not read this document. Check its format or select a smaller section.",
        }
    with _LOCK:
        if key in _JOBS:
            _JOBS[key].update(final, end=time.monotonic())


def submit(owner, raw, provider, refresh=False, quality="accurate"):
    from . import assistant

    if provider not in ("gemini", "openai_compat", "local", "vision", "reviewed"):
        raise ValueError("Select an import method.")
    quality = str(quality or "accurate").lower()
    if quality not in assistant.HANDOUT_QUALITIES:
        quality = "accurate"
    if provider == "gemini":
        model_id = f"{quality}:{assistant.resolve_handout_model(quality)}"
    elif provider == "openai_compat":
        model_id = os.getenv("OPENAI_COMPAT_MODEL", "")
    else:
        model_id = ""
    if provider in ("local", "vision"):
        from .raster_import import configured_model

        model, _ = configured_model()
        if model:
            stat = model.stat()
            model_id = sha256(f"{model.resolve()}:{stat.st_size}:{stat.st_mtime_ns}".encode()).hexdigest()
    digest = (CACHE_KEY_VERSION, owner, provider, model_id, sha256(raw).digest())
    digest_key = sha256(
        f"{CACHE_KEY_VERSION}|{owner}|{provider}|{model_id}|".encode() + sha256(raw).digest()
    ).hexdigest()
    with _LOCK:
        prune()
        for key, job in reversed(list(_JOBS.items())):
            if job.get("digest") != digest:
                continue
            if "end" not in job:
                return {"id": key, "cached": False}
            if "result" in job and not refresh:
                refreshed = None
                try:
                    candidate = _refresh_cached_drawings(job.get("result"))
                    if _valid_cached_result(candidate):
                        refreshed = candidate
                except Exception:
                    refreshed = None
                if refreshed is None:
                    # Corrupt/incomplete memory entry: discard and regenerate.
                    _JOBS.pop(key, None)
                    continue
                job["result"] = refreshed
                return {"id": key, "cached": True}
        if not refresh and provider in ("gemini", "openai_compat") and _disk_cache_enabled():
            cached = _load_disk_cache(digest_key)
            if cached is not None and _valid_cached_result(cached):
                key = secrets.token_urlsafe(24)
                now = time.monotonic()
                _JOBS[key] = {
                    "owner": owner,
                    "start": now,
                    "end": now,
                    "digest": digest,
                    "stage": "Review results",
                    "result": cached,
                }
                return {"id": key, "cached": True}
        active = [j for j in _JOBS.values() if "end" not in j]
        if len(active) >= 4 or sum(j["owner"] == owner for j in active) >= 2:
            raise ValueError("An import is already running. Wait for it to finish.")
        while len(_JOBS) >= 12:
            del _JOBS[next(k for k, j in _JOBS.items() if "end" in j)]
        key = secrets.token_urlsafe(24)
        _JOBS[key] = {
            "owner": owner,
            "start": time.monotonic(),
            "digest": digest,
            "stage": "Queued",
        }
        _POOL.submit(work, key, raw, provider, digest_key, quality)
        return {"id": key, "cached": False}


def status(owner, key):
    with _LOCK:
        prune()
        job = _JOBS.get(str(key))
        if not job or job["owner"] != owner:
            raise ValueError(
                "This import is unavailable or has expired. Select the document again."
            )
        return {
            **{k: job[k] for k in ("stage", "result", "error") if k in job},
            "seconds": round(job.get("end", time.monotonic()) - job["start"], 1),
        }
