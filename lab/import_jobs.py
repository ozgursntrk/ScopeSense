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
CACHE_VERSION = "v6"
DISK_CACHE = None  # None = auto (enabled in server, disabled under manage.py test)


def _disk_cache_enabled():
    if DISK_CACHE is not None:
        return bool(DISK_CACHE)
    return "test" not in sys.argv


def _cache_file(digest_key):
    folder = Path(settings.DATA) / "import_cache"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / (digest_key + ".json")


def _refresh_cached_drawings(data):
    """Re-render SVGs/graph views and re-evaluate incomplete drafts locally.

    Old cached drafts without a shared Circuit Graph keep their legacy SVG
    fallback, while graph-aware drafts regenerate `views` and `graph_issues`
    from the saved graph so the UI never receives a stale schema.
    """
    if not isinstance(data, dict) or not isinstance(data.get("circuits"), list):
        return data
    from .handout import _apply_graph_views, review
    from .schematic import svg

    def refresh(item):
        if not isinstance(item, dict):
            return item
        graph = item.get("graph") if isinstance(item.get("graph"), dict) else None
        if item.get("ok") and item.get("netlist"):
            updated = dict(item)
            try:
                from .experiment_cases import wiring_warnings

                warnings = list(item.get("warnings", []))
                issues = wiring_warnings(item["netlist"])
                updated = {**updated, "svg": svg(item["netlist"])}
                if issues:
                    updated.update(
                        check=True,
                        wiring_issues=issues,
                        warnings=list(dict.fromkeys(issues + warnings)),
                    )
            except ValueError:
                pass
            if graph:
                updated = _apply_graph_views(item, updated)
            return updated
        if not item.get("ok") and item.get("input"):
            try:
                refreshed = review(item["input"])
            except Exception:
                refreshed = None
            if isinstance(refreshed, dict):
                if graph and not isinstance(refreshed.get("graph"), dict):
                    refreshed = _apply_graph_views(item, refreshed)
                return refreshed
        if graph:
            return _apply_graph_views(item, dict(item))
        return item

    return {**data, "circuits": [refresh(item) for item in data["circuits"]]}


def _load_disk_cache(digest_key):
    path = _cache_file(digest_key)
    if not path.is_file():
        return None
    try:
        if time.time() - path.stat().st_mtime > DISK_TTL:
            path.unlink(missing_ok=True)
            return None
        return _refresh_cached_drawings(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return None


def _save_disk_cache(digest_key, data):
    try:
        _cache_file(digest_key).write_text(json.dumps(data), encoding="utf-8")
    except (OSError, TypeError, ValueError):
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
    digest = (CACHE_VERSION, owner, provider, model_id, sha256(raw).digest())
    digest_key = sha256(
        f"{CACHE_VERSION}|{owner}|{provider}|{model_id}|".encode() + sha256(raw).digest()
    ).hexdigest()
    with _LOCK:
        prune()
        for key, job in reversed(_JOBS.items()):
            if job["digest"] == digest and ("end" not in job or ("result" in job and not refresh)):
                return {"id": key, "cached": "result" in job}
        if not refresh and provider in ("gemini", "openai_compat") and _disk_cache_enabled():
            cached = _load_disk_cache(digest_key)
            if cached is not None:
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
