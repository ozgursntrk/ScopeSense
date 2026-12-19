"""Short-lived teacher-owned jobs in the single-process Waitress demo."""

import logging
import os
import secrets
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256

from .handout import import_handout
from .local_import import local_handout

_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="handout")
_LOCK = threading.RLock()
_JOBS = {}
TTL = 600


def prune():
    now = time.monotonic()
    for key, job in list(_JOBS.items()):
        if job.get("end") and now - job["end"] > TTL:
            del _JOBS[key]


def work(key, raw, provider):
    def progress(stage):
        with _LOCK:
            _JOBS[key]["stage"] = stage

    try:
        progress("Opening document")
        if provider == "gemini":
            data = import_handout(raw, progress)
        else:
            progress("Scanning the document on this computer")
            data = local_handout(
                raw,
                vision=provider == "vision",
                progress=progress,
                reviewed_only=provider == "reviewed",
            )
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
        _JOBS[key].update(final, end=time.monotonic())


def submit(owner, raw, provider, refresh=False):
    if provider not in ("gemini", "local", "vision", "reviewed"):
        raise ValueError("Select an import method.")
    digest = (owner, provider, os.getenv("GEMINI_HANDOUT_MODEL", ""), sha256(raw).digest())
    with _LOCK:
        prune()
        for key, job in reversed(_JOBS.items()):
            if job["digest"] == digest and ("end" not in job or ("result" in job and not refresh)):
                return {"id": key, "cached": "result" in job}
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
        _POOL.submit(work, key, raw, provider)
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
