"""Cache consistency, isolation, concurrency and corruption tests."""

import json
import os
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from django.test import SimpleTestCase

from . import circuit_graph as cg
from . import import_jobs
from .tests import EX, NET

RAW = (EX / "RC-handout.pdf").read_bytes()
MODEL_ID = "accurate:fake-model"


def fresh_result(title="Fresh cached RC"):
    return {
        "circuits": [
            {
                "title": title,
                "netlist": NET,
                "metrics": ["vpp"],
                "page": 1,
            }
        ]
    }


def wait_status(owner, key, timeout=5.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        status = import_jobs.status(owner, key)
        if "result" in status or "error" in status:
            return status
        time.sleep(0.02)
    raise AssertionError(f"import job did not finish: {key}")


def cache_digest(owner, raw=RAW, provider="gemini", model_id=MODEL_ID):
    return (
        import_jobs.CACHE_KEY_VERSION,
        owner,
        provider,
        model_id,
        sha256(raw).digest(),
    )


def cache_key(owner, raw=RAW, provider="gemini", model_id=MODEL_ID):
    return sha256(
        f"{import_jobs.CACHE_KEY_VERSION}|{owner}|{provider}|{model_id}|".encode()
        + sha256(raw).digest()
    ).hexdigest()


def stale_divider_graph(r1="1k", r2="1k"):
    graph = cg.new_graph(1, 200, 100, (0, 0, 180, 80))
    for ident, kind, nets, value, point in (
        ("V1", "V", ("in", "0"), "0", (10, 20)),
        ("R1", "R", ("in", "out"), r1, (50, 20)),
        ("R2", "R", ("out", "0"), r2, (90, 20)),
    ):
        cg.add_component(
            graph,
            ident,
            kind,
            [
                {"name": "a", "point": point, "net": nets[0]},
                {"name": "b", "point": (point[0] + 10, point[1]), "net": nets[1]},
            ],
            value=value,
            evidence=[{"kind": "stroke", "stroke": 0}],
        )
    graph["rows"] = cg.graph_to_rows(graph)
    cg.finalize_graph(graph)
    return graph


class CacheConsistencyTests(SimpleTestCase):
    def setUp(self):
        import_jobs._JOBS.clear()
        self.addCleanup(import_jobs._JOBS.clear)

    def _patched_env(self):
        return (
            patch.dict(os.environ, {"ENABLE_GEMINI": "1", "GEMINI_API_KEY": "test"}),
            patch("lab.assistant.resolve_handout_model", return_value="fake-model"),
        )

    def test_cache_revision_invalidates_old_version_entries(self):
        env_patch, model_patch = self._patched_env()
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td) / "import_cache"
            folder.mkdir(parents=True)
            old_key = sha256(
                f"v6|999|gemini|{MODEL_ID}|".encode() + sha256(RAW).digest()
            ).hexdigest()
            (folder / (old_key + ".json")).write_text(
                json.dumps(fresh_result("STALE_V6_ENTRY")), encoding="utf-8"
            )
            with (
                env_patch,
                model_patch,
                patch("lab.import_jobs.DISK_CACHE", True),
                patch("lab.import_jobs.settings.DATA", Path(td)),
                patch("lab.assistant.cloud", side_effect=lambda *a, **k: fresh_result()) as cloud,
            ):
                self.assertNotEqual(import_jobs.CACHE_KEY_VERSION, "v6")
                job = import_jobs.submit(999, RAW, "gemini")
                self.assertFalse(job["cached"])
                status = wait_status(999, job["id"])
                self.assertIn("result", status)
                self.assertNotIn("STALE_V6_ENTRY", json.dumps(status["result"]))
                self.assertEqual(cloud.call_count, 1)
                # New revision key was written and can be reused without API.
                import_jobs._JOBS.clear()
                hit = import_jobs.submit(999, RAW, "gemini")
                self.assertTrue(hit["cached"])
                self.assertEqual(cloud.call_count, 1)

    def test_corrupt_invalid_and_expired_disk_cache_is_discarded(self):
        env_patch, model_patch = self._patched_env()
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td) / "import_cache"
            folder.mkdir(parents=True)
            path = folder / (cache_key(999) + ".json")
            with (
                env_patch,
                model_patch,
                patch("lab.import_jobs.DISK_CACHE", True),
                patch("lab.import_jobs.settings.DATA", Path(td)),
                patch("lab.assistant.cloud", side_effect=lambda *a, **k: fresh_result()) as cloud,
            ):
                path.write_text("{truncated json", encoding="utf-8")
                job = import_jobs.submit(999, RAW, "gemini")
                status = wait_status(999, job["id"])
                self.assertIn("result", status)
                self.assertEqual(cloud.call_count, 1)

                import_jobs._JOBS.clear()
                path.write_text(json.dumps({"circuits": "not-a-list"}), encoding="utf-8")
                job = import_jobs.submit(999, RAW, "gemini")
                status = wait_status(999, job["id"])
                self.assertIn("result", status)
                self.assertEqual(cloud.call_count, 2)

                import_jobs._JOBS.clear()
                path.write_text(json.dumps(fresh_result("EXPIRED_OLD")), encoding="utf-8")
                old = time.time() - import_jobs.DISK_TTL - 30
                os.utime(path, (old, old))
                job = import_jobs.submit(999, RAW, "gemini")
                status = wait_status(999, job["id"])
                self.assertIn("result", status)
                self.assertNotIn("EXPIRED_OLD", json.dumps(status["result"]))
                self.assertEqual(cloud.call_count, 3)

    def test_memory_cache_refresh_suppresses_stale_graph_and_corrupt_result(self):
        env_patch, model_patch = self._patched_env()
        raw = RAW
        graph = stale_divider_graph()
        stale_result = {
            "circuits": [
                {
                    "title": "Edited divider",
                    "ok": True,
                    "netlist": "V1 in 0 0\nR1 in out 2k\nR2 out 0 1k",
                    "config": {"source": "V1", "output": "out"},
                    "graph": graph,
                    "views": {
                        "reconstructed": "<svg>stale</svg>",
                        "optimized": "<svg>stale</svg>",
                    },
                    "graph_issues": [{"kind": "old", "message": "stale"}],
                }
            ]
        }
        key = "memory-key"
        digest = cache_digest(999, raw=raw)
        import_jobs._JOBS[key] = {
            "owner": 999,
            "start": time.monotonic(),
            "end": time.monotonic(),
            "digest": digest,
            "stage": "Review results",
            "result": stale_result,
        }
        with (
            env_patch,
            model_patch,
            patch("lab.import_jobs.DISK_CACHE", False),
            patch("lab.assistant.cloud", side_effect=AssertionError("Unexpected API call")),
        ):
            hit = import_jobs.submit(999, raw, "gemini")
            self.assertEqual(hit["id"], key)
            self.assertTrue(hit["cached"])
            item = import_jobs.status(999, key)["result"]["circuits"][0]
            self.assertNotIn("graph", item)
            self.assertTrue(item["check"])
            self.assertNotIn("reconstructed", item.get("views", {}))
            self.assertIn("optimized", item.get("views", {}))
            self.assertEqual(item["netlist"], "V1 in 0 0\nR1 in out 2k\nR2 out 0 1k")
            self.assertNotIn("stale", [i["message"] for i in item["graph_issues"]])

        # Corrupt memory result is dropped and regenerated instead of shown.
        import_jobs._JOBS.clear()
        import_jobs._JOBS[key] = {
            "owner": 999,
            "start": time.monotonic(),
            "end": time.monotonic(),
            "digest": digest,
            "stage": "Review results",
            "result": {"circuits": "corrupt"},
        }
        with (
            env_patch,
            model_patch,
            patch("lab.import_jobs.DISK_CACHE", False),
            patch("lab.assistant.cloud", side_effect=lambda *a, **k: fresh_result("Regenerated")) as cloud,
        ):
            job = import_jobs.submit(999, raw, "gemini")
            self.assertFalse(job["cached"])
            self.assertNotEqual(job["id"], key)
            status = wait_status(999, job["id"])
            self.assertIn("result", status)
            self.assertIn("Regenerated", json.dumps(status["result"]))
            self.assertEqual(cloud.call_count, 1)

    def test_manual_edits_survive_cache_refresh(self):
        edited_ok = {
            "title": "Manual RC",
            "ok": True,
            "netlist": "V1 in 0 0\nR1 in out 1k\nR2 out 0 2k",
            "config": {"source": "V1", "output": "out"},
            "warnings": ["old wiring issue", "keep this note"],
            "wiring_issues": ["old wiring issue"],
            "views": {"reconstructed": "<svg>stale</svg>"},
            "graph_issues": [{"kind": "old", "message": "stale"}],
            "svg": "<svg>stale</svg>",
        }
        refreshed = import_jobs._refresh_cached_drawings({"circuits": [edited_ok]})["circuits"][0]
        self.assertEqual(refreshed["netlist"], edited_ok["netlist"])
        self.assertEqual(refreshed["config"], edited_ok["config"])
        self.assertIn("<svg", refreshed["svg"])
        self.assertNotIn("views", refreshed)
        self.assertNotIn("graph_issues", refreshed)
        self.assertNotIn("wiring_issues", refreshed)
        self.assertIn("keep this note", refreshed["warnings"])
        self.assertNotIn("old wiring issue", refreshed["warnings"])

        # Incomplete cached item: manual netlist/config edits stored on the
        # item must be reviewed, not overwritten by the older input snapshot.
        old_input = {
            "title": "Manual divider",
            "netlist": "V1 in 0 0\nR1 in out ?\nR2 out 0 1k",
            "config": {"source": "V1", "output": "missing", "frequency": 1000, "amplitude": 1},
        }
        incomplete = {
            "title": "Manual divider",
            "ok": False,
            "netlist": "V1 in 0 0\nR1 in out 2k\nR2 out 0 1k",
            "config": {"source": "V1", "output": "out", "frequency": 1000, "amplitude": 1},
            "input": old_input,
            "values": {"R1": "2k"},
            "original_wiring": "V1 in 0 0\nR1 in out ?",
        }
        refreshed_incomplete = import_jobs._refresh_cached_drawings(
            {"circuits": [incomplete]}
        )["circuits"][0]
        self.assertTrue(refreshed_incomplete["ok"])
        self.assertIn("2k", refreshed_incomplete["netlist"])
        self.assertEqual(refreshed_incomplete["config"]["output"], "out")
        self.assertEqual(refreshed_incomplete["values"], {"R1": "2k"})
        self.assertEqual(
            refreshed_incomplete["original_wiring"], "V1 in 0 0\nR1 in out ?"
        )

    def test_simultaneous_same_pdf_uploads_use_one_job_and_one_api_call(self):
        env_patch, model_patch = self._patched_env()
        started = threading.Event()
        release = threading.Event()
        calls = []

        def fake_cloud(*args, **kwargs):
            calls.append(1)
            started.set()
            if not release.wait(5):
                raise TimeoutError("test gate was not released")
            return fresh_result("Concurrent")

        with (
            env_patch,
            model_patch,
            patch("lab.import_jobs.DISK_CACHE", False),
            patch("lab.assistant.cloud", side_effect=fake_cloud),
        ):
            try:
                first = import_jobs.submit(999, RAW, "gemini")
                self.assertTrue(started.wait(5))
                with ThreadPoolExecutor(max_workers=6) as pool:
                    futures = [
                        pool.submit(import_jobs.submit, 999, RAW, "gemini")
                        for _ in range(6)
                    ]
                    replies = [future.result(timeout=5) for future in futures]
                self.assertTrue(all(reply["id"] == first["id"] for reply in replies))
                self.assertTrue(all(reply["cached"] is False for reply in replies))
                self.assertEqual(len(calls), 1)
                release.set()
                status = wait_status(999, first["id"])
                self.assertIn("result", status)
                self.assertEqual(len(calls), 1)
            finally:
                release.set()

    def test_disk_and_memory_cache_are_isolated_per_owner(self):
        env_patch, model_patch = self._patched_env()
        counter = {"n": 0}

        def fake_cloud(*args, **kwargs):
            counter["n"] += 1
            return fresh_result(f"Owner result {counter['n']}")

        with tempfile.TemporaryDirectory() as td:
            with (
                env_patch,
                model_patch,
                patch("lab.import_jobs.DISK_CACHE", True),
                patch("lab.import_jobs.settings.DATA", Path(td)),
                patch("lab.assistant.cloud", side_effect=fake_cloud),
            ):
                first = import_jobs.submit(111, RAW, "gemini")
                first_status = wait_status(111, first["id"])
                self.assertIn("Owner result 1", json.dumps(first_status["result"]))
                second = import_jobs.submit(222, RAW, "gemini")
                self.assertNotEqual(first["id"], second["id"])
                self.assertFalse(second["cached"])
                second_status = wait_status(222, second["id"])
                self.assertIn("Owner result 2", json.dumps(second_status["result"]))
                self.assertEqual(counter["n"], 2)

                with self.assertRaises(ValueError):
                    import_jobs.status(111, second["id"])
                with self.assertRaises(ValueError):
                    import_jobs.status(222, first["id"])

                # Simulated restart: each owner loads only their own disk entry.
                import_jobs._JOBS.clear()
                hit1 = import_jobs.submit(111, RAW, "gemini")
                hit2 = import_jobs.submit(222, RAW, "gemini")
                self.assertTrue(hit1["cached"] and hit2["cached"])
                self.assertNotEqual(hit1["id"], hit2["id"])
                self.assertIn(
                    "Owner result 1",
                    json.dumps(import_jobs.status(111, hit1["id"])["result"]),
                )
                self.assertIn(
                    "Owner result 2",
                    json.dumps(import_jobs.status(222, hit2["id"])["result"]),
                )
                self.assertEqual(counter["n"], 2)
