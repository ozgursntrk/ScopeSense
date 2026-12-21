"""Tests for persistent raster review drafts, validation, approval, diff and isolation."""

import hashlib
import json
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from rest_framework.test import APIClient

from . import raster_review
from .models import Experiment, LabAssignment, RasterReviewDraft

ROOT = Path(__file__).resolve().parents[1]
FIXTURE_DIR = ROOT / "tmp" / "input"


def load_fixture(name):
    if (FIXTURE_DIR / name).is_file():
        return json.loads((FIXTURE_DIR / name).read_text(encoding="utf-8"))
    # School PDFs and derived fixtures stay local. Exercise the same API on CI.
    issues = [
        {"kind": "missing_value", "component": "R1", "message": "R1 has no value."},
        {"kind": "ground_contact", "message": "G1 has no verified connection."},
    ]
    return {"incomplete_figures": [minimal_figure(identity=name, flags=True, unknowns=issues)]}


def source_fixture(name):
    if (FIXTURE_DIR / name).is_file():
        return (FIXTURE_DIR / name).read_bytes()
    from .test_night_raster import _diagram_image, _pdf

    return _pdf(_diagram_image())


def minimal_figure(
    identity="fig-mini",
    page=1,
    flags=False,
    unknowns=None,
    value="?",
    extra_pin=False,
):
    bbox_v = [100.0, 600.0, 130.0, 640.0]
    bbox_r1 = [200.0, 600.0, 230.0, 640.0]
    bbox_r2 = [300.0, 600.0, 330.0, 640.0]
    v_pins = [
        {"name": "p1", "point": [115.0, 620.0], "net": "in"},
        {"name": "p2", "point": [115.0, 600.0], "net": "0"},
    ] if value != "?" else []
    r1_pins = [
        {"name": "p1", "point": [215.0, 620.0], "net": "in"},
        {"name": "p2", "point": [215.0, 600.0], "net": "out"},
    ] if value != "?" else []
    r2_pins = [
        {"name": "p1", "point": [315.0, 620.0], "net": "out"},
        {"name": "p2", "point": [315.0, 600.0], "net": "0"},
    ] if value != "?" else []
    if extra_pin:
        r1_pins = r1_pins + [{"name": "p3", "point": [220.0, 610.0], "net": "x"}]
    component_flags = (
        {
            "orientation_uncertain": True,
            "pin_order_uncertain": True,
            "polarity_uncertain": True,
            "partial_contacts": True,
        }
        if flags
        else {}
    )
    graph_components = [
        {
            "id": "V1",
            "kind": "V",
            "type": "voltage_source",
            "value": value,
            "bbox": bbox_v,
            "pins": v_pins,
            "confidence": 0.91,
            "evidence": [],
            **component_flags,
        },
        {
            "id": "R1",
            "kind": "R",
            "type": "resistor",
            "value": value,
            "bbox": bbox_r1,
            "pins": r1_pins,
            "confidence": 0.88,
            "evidence": [],
            **component_flags,
        },
        {
            "id": "R2",
            "kind": "R",
            "type": "resistor",
            "value": value,
            "bbox": bbox_r2,
            "pins": r2_pins,
            "confidence": 0.86,
            "evidence": [],
            **component_flags,
        },
    ]
    return {
        "page": page,
        "figure": identity,
        "title": f"Raster review · {identity}",
        "staff_only": True,
        "review_only": True,
        "auto_grade": False,
        "draft_emitted": False,
        "status": "incomplete",
        "reason": "Raster contacts require manual review." if value == "?" else "",
        "warnings": ["Raster review only."],
        "symbols": [
            {"id": "V1", "class": "voltage_source", "box": [0.1, 0.1, 0.2, 0.2], "score": 0.91, "page_bbox": bbox_v},
            {"id": "R1", "class": "resistor", "box": [0.3, 0.1, 0.4, 0.2], "score": 0.88, "page_bbox": bbox_r1},
            {"id": "R2", "class": "resistor", "box": [0.5, 0.1, 0.6, 0.2], "score": 0.86, "page_bbox": bbox_r2},
            {"id": "G1", "class": "ground", "box": [0.7, 0.1, 0.78, 0.18], "score": 0.82, "page_bbox": [400.0, 580.0, 430.0, 600.0]},
        ],
        "wiring": {"segments": [], "junctions": [], "contacts": [], "warnings": []},
        "crop": {
            "crop_pixels": [100, 100, 600, 700],
            "crop_size": [500, 600],
            "working_size": [500, 600],
            "render_scale": [1.95751634, 1.95707071],
            "detector_scale": [1.0, 1.0],
            "bbox_points": [100.0, 100.0, 500.0, 700.0],
        },
        "graph": {
            "schema": "scopesense.circuit_graph/1",
            "page": page,
            "source": {
                "width": 612.0,
                "height": 792.0,
                "coordinate_system": "pdf-points-bottom-left",
                "raster": {
                    "crop_pixels": [100, 100, 600, 700],
                    "crop_size": [500, 600],
                    "working_size": [500, 600],
                    "render_size": [1198, 1550],
                    "render_scale": [1.95751634, 1.95707071],
                    "detector_scale": [1.0, 1.0],
                    "bbox_points": [100.0, 100.0, 500.0, 700.0],
                },
            },
            "figure": {"id": identity, "bbox": [100.0, 100.0, 500.0, 700.0]},
            "components": graph_components,
            "wires": [
                {"points": [[130.0, 620.0], [200.0, 620.0]], "confidence": 0.75, "evidence": [{"kind": "raster-wire-segment"}]},
                {"points": [[230.0, 600.0], [300.0, 600.0]], "confidence": 0.75, "evidence": [{"kind": "raster-wire-segment"}]},
            ],
            "junctions": [
                {"point": [215.0, 620.0], "kind": "dot", "verified": True, "evidence": []},
                {"point": [315.0, 600.0], "kind": "tee", "verified": True, "evidence": []},
            ],
            "labels": [{"text": "GND", "bbox": [400.0, 580.0, 430.0, 600.0], "role": "ground", "confidence": 0.82}],
            "ports": [],
            "nets": [{"name": "in", "pins": [{"component": "V1", "pin": "p1"}], "ground": False}],
            "unknowns": deepcopy(unknowns or []),
            "confidence": 0.52,
            "warnings": [],
            "graph_issues": [],
        },
        "graph_issues": [],
    }


def solved_graph():
    return {
        "components": [
            {
                "original_id": "V1",
                "symbol_index": 0,
                "added": False,
                "id": "V1",
                "kind": "V",
                "type": "voltage_source",
                "value": "5",
                "pins": [
                    {"label": "Positive (+)", "net": "in"},
                    {"label": "Negative (-)", "net": "0"},
                ],
                "confirmations": {"orientation": False, "pin_order": False, "polarity": False},
            },
            {
                "original_id": "R1",
                "symbol_index": 1,
                "added": False,
                "id": "R1",
                "kind": "R",
                "type": "resistor",
                "value": "1k",
                "pins": [
                    {"label": "Terminal A", "net": "in"},
                    {"label": "Terminal B", "net": "out"},
                ],
                "confirmations": {"orientation": False, "pin_order": False, "polarity": False},
            },
            {
                "original_id": "R2",
                "symbol_index": 2,
                "added": False,
                "id": "R2",
                "kind": "R",
                "type": "resistor",
                "value": "2k",
                "pins": [
                    {"label": "Terminal A", "net": "out"},
                    {"label": "Terminal B", "net": "0"},
                ],
                "confirmations": {"orientation": False, "pin_order": False, "polarity": False},
            },
        ],
        "checkConfig": {
            "source": "V1",
            "output": "out",
            "frequency": "1000",
            "amplitude": "1",
            "waveform": "sine",
        },
        "confirmations": {"ground": False, "junction": False, "reviewed": False},
        "notes": "",
    }


def register_payload(figure, fingerprint="a" * 64, **overrides):
    meta = figure if isinstance(figure, dict) else {}
    data = {
        "figure": figure,
        "source_fingerprint": fingerprint,
        "source_name": "handout.pdf",
        "page": meta.get("page", 1),
        "figure_identity": meta.get("figure", "fig-mini"),
        "title": meta.get("title") or "Raster figure",
    }
    data.update(overrides)
    return data


class RasterReviewBaseMixin:
    @classmethod
    def setUpTestData(cls):
        cls.teacher = User.objects.create_user("teacher1", password="pass", is_staff=True)
        cls.teacher2 = User.objects.create_user("teacher2", password="pass", is_staff=True)
        cls.student = User.objects.create_user("student1", password="pass")
        cls.other_student = User.objects.create_user("student2", password="pass")

    def client_for(self, user):
        client = APIClient()
        if user is not None:
            client.force_authenticate(user=user)
        return client

    def create_draft(self, figure=None, user=None, edited_graph=None, fingerprint="a" * 64, **overrides):
        figure = figure if figure is not None else minimal_figure()
        payload = register_payload(figure, fingerprint=fingerprint, **overrides)
        if edited_graph is not None:
            payload["edited_graph"] = edited_graph
        response = self.client_for(user or self.teacher).post(
            "/api/raster/drafts/", payload, format="json"
        )
        self.assertIn(response.status_code, (200, 201), response.data)
        return response

    def draft_obj(self, response):
        return RasterReviewDraft.objects.get(pk=response.data["draft"]["id"])


class RasterDraftModelAndServiceTests(RasterReviewBaseMixin, TestCase):
    def test_canonical_json_and_digest_are_stable(self):
        a = {"b": 1, "a": [2, 3]}
        b = {"a": [2, 3], "b": 1}
        self.assertEqual(raster_review.canonical_json(a), raster_review.canonical_json(b))
        self.assertEqual(raster_review.digest_json(a), raster_review.digest_json(b))
        self.assertEqual(len(raster_review.digest_json(a)), 64)

    def test_fingerprint_bytes_matches_hashlib_and_rejects_other_types(self):
        raw = b"%PDF-1.4 demo"
        self.assertEqual(raster_review.fingerprint_bytes(raw), hashlib.sha256(raw).hexdigest())
        with self.assertRaises(ValueError):
            raster_review.fingerprint_bytes("not bytes")

    def test_source_fingerprint_requires_sha256_hex(self):
        value = raster_review.normalize_source_fingerprint("A" * 64)
        self.assertEqual(value, "a" * 64)
        for bad in ("", "abc", "z" * 64, "a" * 63, None):
            with self.assertRaises(ValueError):
                raster_review.normalize_source_fingerprint(bad)

    def test_figure_identity_derived_is_stable_and_changes_with_figure(self):
        fig = minimal_figure()
        ident1 = raster_review.build_figure_identity(fig)
        ident2 = raster_review.build_figure_identity(deepcopy(fig))
        self.assertEqual(ident1, ident2)
        self.assertTrue(ident1.startswith("fig-"))
        other = minimal_figure(identity="fig-other")
        self.assertNotEqual(ident1, raster_review.build_figure_identity(other))
        self.assertEqual(raster_review.build_figure_identity(fig, " explicit-id "), "explicit-id")

    def test_default_edited_graph_mirrors_detected_components_and_pins(self):
        fig = minimal_figure(value="1k")
        graph = raster_review.default_edited_graph(fig)
        self.assertEqual(graph["schema"], "scopesense.raster_edit/1")
        self.assertEqual([c["id"] for c in graph["components"]], ["V1", "R1", "R2"])
        r1 = graph["components"][1]
        self.assertEqual(r1["original_id"], "R1")
        self.assertEqual([p["net"] for p in r1["pins"]], ["in", "out"])
        self.assertEqual(graph["checkConfig"]["source"], "V1")
        self.assertEqual(graph["checkConfig"]["output"], "in")
        self.assertFalse(graph["confirmations"]["ground"])

    def test_default_graph_from_real_fixtures_preserves_components_and_missing_pins(self):
        for name in ("raster-3.json", "raster-5.json"):
            data = load_fixture(name)
            figure = data["incomplete_figures"][0]
            graph = raster_review.default_edited_graph(figure)
            self.assertEqual(
                len(graph["components"]),
                len(figure["graph"]["components"]),
            )
            self.assertTrue(any(not pin["net"] for comp in graph["components"] for pin in comp["pins"]))
            self.assertTrue(any(comp["value"] == "?" for comp in graph["components"]))

    def test_original_component_metadata_maps_flags_and_figure_confirmations(self):
        unknowns = [
            {"kind": "uncertain_orientation", "message": "R1: orientation uncertain.", "component": "R1"},
            {"kind": "ground_contact", "message": "G1 (ground): no reliable contact found."},
            {"kind": "ambiguous_pin_junction", "message": "1 pin touches multiple wires."},
            {"kind": "custom_warning", "message": "Something unusual."},
        ]
        fig = minimal_figure(flags=True, unknowns=unknowns)
        meta = raster_review.original_component_metadata(fig)
        self.assertTrue(meta["components"]["R1"]["required"]["orientation"])
        self.assertTrue(meta["components"]["R1"]["required"]["pin_order"])
        self.assertTrue(meta["components"]["R1"]["required"]["polarity"])
        self.assertTrue(meta["ground_required"])
        self.assertTrue(meta["junction_required"])
        self.assertTrue(meta["generic_required"])

    def test_register_preserves_original_figure_and_graph_immutably(self):
        fig = minimal_figure()
        before = deepcopy(fig)
        response = self.create_draft(fig)
        self.assertTrue(response.data["created"])
        draft = self.draft_obj(response)
        self.assertEqual(draft.original_figure, before)
        self.assertEqual(draft.original_graph, before["graph"])
        self.assertEqual(draft.original_digest, raster_review.digest_json(before))
        self.assertEqual(draft.author, self.teacher)
        self.assertEqual(draft.status, RasterReviewDraft.STATUS_INCOMPLETE)
        self.assertEqual(draft.revision, 1)
        rev = draft.revisions.get(number=1)
        self.assertEqual(rev.kind, "detected")
        self.assertEqual(rev.status, RasterReviewDraft.STATUS_INCOMPLETE)

    def test_register_with_edited_graph_starts_in_editing_status(self):
        fig = minimal_figure()
        response = self.create_draft(fig, edited_graph=solved_graph())
        draft = self.draft_obj(response)
        self.assertEqual(draft.status, RasterReviewDraft.STATUS_EDITING)
        self.assertEqual(draft.revision, 1)
        self.assertEqual(draft.revisions.get(number=1).kind, "manual")
        self.assertNotEqual(draft.original_graph, draft.edited_graph)

    def test_register_duplicate_returns_existing_without_overwriting(self):
        fig = minimal_figure()
        first = self.create_draft(fig)
        d1 = self.draft_obj(first)
        changed_fig = deepcopy(fig)
        changed_fig["title"] = "Changed title"
        second = self.create_draft(changed_fig, edited_graph=solved_graph())
        self.assertEqual(second.status_code, 200)
        self.assertFalse(second.data["created"])
        self.assertEqual(second.data["draft"]["id"], d1.pk)
        d1.refresh_from_db()
        self.assertEqual(d1.title, fig["title"])
        self.assertEqual(d1.original_figure, fig)
        self.assertEqual(d1.edited_graph, raster_review.default_edited_graph(fig))

    def test_same_source_different_page_or_identity_creates_separate_drafts(self):
        f1 = minimal_figure(identity="fig-a", page=1)
        f2 = minimal_figure(identity="fig-a", page=2)
        f3 = minimal_figure(identity="fig-b", page=1)
        d1 = self.draft_obj(self.create_draft(f1))
        d2 = self.draft_obj(self.create_draft(f2))
        d3 = self.draft_obj(self.create_draft(f3))
        self.assertEqual(len({d1.pk, d2.pk, d3.pk}), 3)
        self.assertEqual(RasterReviewDraft.objects.filter(author=self.teacher).count(), 3)

    def test_register_rejects_invalid_payloads(self):
        client = self.client_for(self.teacher)
        cases = [
            register_payload(minimal_figure(), fingerprint="bad"),
            register_payload("not-a-figure"),
            register_payload(minimal_figure(), page=0),
            register_payload(minimal_figure(), edited_graph={"components": "nope"}),
        ]
        for payload in cases:
            response = client.post("/api/raster/drafts/", payload, format="json")
            self.assertEqual(response.status_code, 400)
        self.assertEqual(RasterReviewDraft.objects.count(), 0)

    def test_register_rejects_oversized_edited_graph(self):
        huge = solved_graph()
        huge["notes"] = "x" * 600_000
        response = self.client_for(self.teacher).post(
            "/api/raster/drafts/",
            register_payload(minimal_figure(), edited_graph=huge),
            format="json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(RasterReviewDraft.objects.count(), 0)

    def test_normalize_edited_graph_normalizes_ground_and_sanitizes_fields(self):
        graph = solved_graph()
        graph["components"][0]["pins"][1]["net"] = "GND"
        graph["components"][1]["value"] = ""
        graph["components"][1]["extra"] = "drop"
        graph["checkConfig"]["source"] = 123
        normalized = raster_review.normalize_edited_graph(graph, minimal_figure())
        self.assertEqual(normalized["components"][0]["pins"][1]["net"], "0")
        self.assertEqual(normalized["components"][1]["value"], "?")
        self.assertNotIn("extra", normalized["components"][1])
        self.assertEqual(normalized["checkConfig"]["source"], "123")

    def test_normalize_edited_graph_caps_component_and_pin_counts(self):
        graph = solved_graph()
        graph["components"] = [deepcopy(graph["components"][0]) for _ in range(81)]
        with self.assertRaises(ValueError):
            raster_review.normalize_edited_graph(graph, minimal_figure())
        graph2 = solved_graph()
        graph2["components"][0]["pins"] = [{"net": "0"}] * 12
        normalized = raster_review.normalize_edited_graph(graph2, minimal_figure())
        self.assertEqual(len(normalized["components"][0]["pins"]), raster_review.MAX_PINS + 2)

    def test_graph_semantic_signature_ignores_pin_metadata_but_tracks_changes(self):
        graph = solved_graph()
        base_sig = raster_review.graph_semantic_signature(
            raster_review.normalize_edited_graph(graph, minimal_figure())
        )
        graph2 = deepcopy(graph)
        graph2["components"][0]["pins"][0]["detected"] = True
        graph2["components"][0]["pins"][0]["point"] = [1.0, 2.0]
        sig2 = raster_review.graph_semantic_signature(
            raster_review.normalize_edited_graph(graph2, minimal_figure())
        )
        self.assertEqual(base_sig, sig2)
        graph2["components"][0]["value"] = "9"
        sig3 = raster_review.graph_semantic_signature(
            raster_review.normalize_edited_graph(graph2, minimal_figure())
        )
        self.assertNotEqual(base_sig, sig3)

    def test_register_api_from_real_raster_fixture_and_isolation(self):
        data = load_fixture("raster-3.json")
        figure = data["incomplete_figures"][0]
        fp = hashlib.sha256(source_fixture("raster-3.pdf")).hexdigest()
        r1 = self.create_draft(figure, fingerprint=fp, title="Real fixture")
        draft = self.draft_obj(r1)
        self.assertEqual(draft.source_fingerprint, fp)
        self.assertEqual(draft.figure_identity, figure["figure"])
        self.assertEqual(draft.original_graph, figure["graph"])
        self.assertTrue(draft.edited_graph["components"])
        r2 = self.create_draft(figure, user=self.teacher2, fingerprint=fp, title="Teacher two")
        d2 = self.draft_obj(r2)
        self.assertNotEqual(draft.pk, d2.pk)
        self.assertEqual(d2.author, self.teacher2)
        self.assertEqual(RasterReviewDraft.objects.count(), 2)


class RasterDraftSaveConflictTests(RasterReviewBaseMixin, TestCase):
    def test_manual_save_creates_revision_and_clears_stale_validation(self):
        r = self.create_draft()
        draft = self.draft_obj(r)
        payload = {
            "edited_graph": solved_graph(),
            "base_revision": draft.revision,
            "kind": "manual",
            "note": "Filled values",
        }
        response = self.client_for(self.teacher).post(
            f"/api/raster/drafts/{draft.pk}/save/", payload, format="json"
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data["saved"])
        self.assertEqual(response.data["revision"], 2)
        draft.refresh_from_db()
        self.assertEqual(draft.revision, 2)
        self.assertEqual(draft.status, RasterReviewDraft.STATUS_EDITING)
        self.assertEqual(draft.validated_revision, 0)
        rev = draft.revisions.get(number=2)
        self.assertEqual(rev.kind, "manual")
        self.assertEqual(rev.note, "Filled values")

    def test_auto_save_creates_auto_revision(self):
        draft = self.draft_obj(self.create_draft())
        response = self.client_for(self.teacher).post(
            f"/api/raster/drafts/{draft.pk}/save/",
            {"edited_graph": solved_graph(), "base_revision": 1, "kind": "auto"},
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        draft.refresh_from_db()
        self.assertEqual(draft.revisions.get(number=2).kind, "auto")

    def test_save_unchanged_graph_returns_unchanged_without_revision(self):
        draft = self.draft_obj(self.create_draft())
        graph = raster_review.default_edited_graph(draft.original_figure)
        response = self.client_for(self.teacher).post(
            f"/api/raster/drafts/{draft.pk}/save/",
            {"edited_graph": graph, "base_revision": 1, "kind": "auto"},
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.data["saved"])
        self.assertTrue(response.data["unchanged"])
        draft.refresh_from_db()
        self.assertEqual(draft.revision, 1)
        self.assertEqual(draft.revisions.count(), 1)

    def test_save_rejects_invalid_kind_and_missing_base_revision(self):
        draft = self.draft_obj(self.create_draft())
        client = self.client_for(self.teacher)
        r1 = client.post(
            f"/api/raster/drafts/{draft.pk}/save/",
            {"edited_graph": solved_graph(), "kind": "bogus", "base_revision": 1},
            format="json",
        )
        r2 = client.post(
            f"/api/raster/drafts/{draft.pk}/save/",
            {"edited_graph": solved_graph(), "kind": "manual"},
            format="json",
        )
        self.assertEqual(r1.status_code, 400)
        self.assertEqual(r2.status_code, 400)
        draft.refresh_from_db()
        self.assertEqual(draft.revision, 1)
        self.assertEqual(draft.edited_graph, raster_review.default_edited_graph(draft.original_figure))

    def test_conflict_detection_returns_409_and_keeps_server_and_client_edits_separate(self):
        r = self.create_draft()
        draft = self.draft_obj(r)
        client = self.client_for(self.teacher)
        first = client.post(
            f"/api/raster/drafts/{draft.pk}/save/",
            {"edited_graph": solved_graph(), "base_revision": 1, "kind": "manual"},
            format="json",
        )
        self.assertEqual(first.status_code, 200)
        stale_graph = solved_graph()
        stale_graph["components"][1]["value"] = "9k"
        conflict = client.post(
            f"/api/raster/drafts/{draft.pk}/save/",
            {"edited_graph": stale_graph, "base_revision": 1, "kind": "manual"},
            format="json",
        )
        self.assertEqual(conflict.status_code, 409)
        self.assertTrue(conflict.data["conflict"])
        self.assertEqual(conflict.data["current_revision"], 2)
        self.assertIn("edited_graph", conflict.data["current"])
        draft.refresh_from_db()
        self.assertEqual(draft.revision, 2)
        self.assertEqual(draft.edited_graph["components"][1]["value"], "1k")
        self.assertEqual(draft.revisions.count(), 2)

    def test_conflict_payload_contains_current_revision_and_client_can_reload_then_save(self):
        draft = self.draft_obj(self.create_draft())
        client = self.client_for(self.teacher)
        client.post(
            f"/api/raster/drafts/{draft.pk}/save/",
            {"edited_graph": solved_graph(), "base_revision": 1, "kind": "manual"},
            format="json",
        )
        detail = client.get(f"/api/raster/drafts/{draft.pk}/")
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.data["draft"]["revision"], 2)
        graph = deepcopy(detail.data["draft"]["edited_graph"])
        graph["components"][1]["value"] = "9k"
        retry = client.post(
            f"/api/raster/drafts/{draft.pk}/save/",
            {"edited_graph": graph, "base_revision": 2, "kind": "manual"},
            format="json",
        )
        self.assertEqual(retry.status_code, 200)
        self.assertEqual(retry.data["revision"], 3)

    def test_invalid_graph_save_is_atomic_and_preserves_existing_draft(self):
        draft = self.draft_obj(self.create_draft(edited_graph=solved_graph()))
        client = self.client_for(self.teacher)
        before = deepcopy(draft.edited_graph)
        bad = client.post(
            f"/api/raster/drafts/{draft.pk}/save/",
            {"edited_graph": {"components": [42]}, "base_revision": 1, "kind": "manual"},
            format="json",
        )
        self.assertEqual(bad.status_code, 400)
        draft.refresh_from_db()
        self.assertEqual(draft.revision, 1)
        self.assertEqual(draft.edited_graph, before)
        self.assertEqual(draft.revisions.count(), 1)

    def test_oversized_save_returns_400_without_mutation(self):
        draft = self.draft_obj(self.create_draft())
        huge = solved_graph()
        huge["notes"] = "x" * 600_000
        response = self.client_for(self.teacher).post(
            f"/api/raster/drafts/{draft.pk}/save/",
            {"edited_graph": huge, "base_revision": 1, "kind": "manual"},
            format="json",
        )
        self.assertEqual(response.status_code, 400)
        draft.refresh_from_db()
        self.assertEqual(draft.revision, 1)

    def test_revision_list_and_detail_and_immutable_snapshots(self):
        draft = self.draft_obj(self.create_draft())
        client = self.client_for(self.teacher)
        first_graph = solved_graph()
        client.post(
            f"/api/raster/drafts/{draft.pk}/save/",
            {"edited_graph": first_graph, "base_revision": 1, "kind": "manual"},
            format="json",
        )
        second_graph = deepcopy(first_graph)
        second_graph["components"][1]["value"] = "3.3k"
        client.post(
            f"/api/raster/drafts/{draft.pk}/save/",
            {"edited_graph": second_graph, "base_revision": 2, "kind": "manual"},
            format="json",
        )
        listing = client.get(f"/api/raster/drafts/{draft.pk}/revisions/")
        self.assertEqual(listing.status_code, 200)
        self.assertEqual([item["number"] for item in listing.data["items"]], [3, 2, 1])
        rev2 = client.get(f"/api/raster/drafts/{draft.pk}/revisions/2/")
        self.assertEqual(rev2.status_code, 200)
        self.assertEqual(rev2.data["revision"]["edited_graph"]["components"][1]["value"], "1k")
        rev3 = client.get(f"/api/raster/drafts/{draft.pk}/revisions/3/")
        self.assertEqual(rev3.data["revision"]["edited_graph"]["components"][1]["value"], "3.3k")
        draft.refresh_from_db()
        self.assertEqual(draft.revisions.count(), 3)
        self.assertEqual(draft.revisions.get(number=1).edited_graph, raster_review.default_edited_graph(draft.original_figure))

    def test_revert_to_previous_revision_creates_new_revision_and_clears_validation(self):
        draft = self.draft_obj(self.create_draft())
        client = self.client_for(self.teacher)
        client.post(
            f"/api/raster/drafts/{draft.pk}/save/",
            {"edited_graph": solved_graph(), "base_revision": 1, "kind": "manual"},
            format="json",
        )
        validated = client.post(
            f"/api/raster/drafts/{draft.pk}/validate/", {"base_revision": 2}, format="json"
        )
        self.assertEqual(validated.data["draft"]["status"], RasterReviewDraft.STATUS_READY_FOR_REVIEW)
        reverted = client.post(
            f"/api/raster/drafts/{draft.pk}/revert/",
            {"revision": 1, "base_revision": 2},
            format="json",
        )
        self.assertEqual(reverted.status_code, 200)
        self.assertTrue(reverted.data["reverted"])
        self.assertEqual(reverted.data["revision"], 3)
        draft.refresh_from_db()
        self.assertEqual(draft.revision, 3)
        self.assertEqual(draft.status, RasterReviewDraft.STATUS_INCOMPLETE)
        self.assertEqual(draft.validated_revision, 0)
        self.assertEqual(draft.validation, {})
        self.assertEqual(draft.revisions.get(number=3).kind, "revert")
        self.assertEqual(draft.revisions.get(number=3).note, "Reverted to revision 1")
        self.assertEqual(draft.edited_graph, raster_review.default_edited_graph(draft.original_figure))

    def test_revert_to_missing_or_current_revision_handling(self):
        draft = self.draft_obj(self.create_draft())
        client = self.client_for(self.teacher)
        missing = client.post(
            f"/api/raster/drafts/{draft.pk}/revert/",
            {"revision": 99, "base_revision": 1},
            format="json",
        )
        self.assertEqual(missing.status_code, 400)
        current = client.post(
            f"/api/raster/drafts/{draft.pk}/revert/",
            {"revision": 1, "base_revision": 1},
            format="json",
        )
        self.assertEqual(current.status_code, 200)
        self.assertFalse(current.data["reverted"])
        self.assertEqual(current.data["revision"], 1)

    def test_revert_conflict_detection(self):
        draft = self.draft_obj(self.create_draft())
        client = self.client_for(self.teacher)
        client.post(
            f"/api/raster/drafts/{draft.pk}/save/",
            {"edited_graph": solved_graph(), "base_revision": 1, "kind": "manual"},
            format="json",
        )
        conflict = client.post(
            f"/api/raster/drafts/{draft.pk}/revert/",
            {"revision": 1, "base_revision": 1},
            format="json",
        )
        self.assertEqual(conflict.status_code, 409)
        draft.refresh_from_db()
        self.assertEqual(draft.revision, 2)

    def test_revert_requires_positive_integer_revision(self):
        draft = self.draft_obj(self.create_draft())
        client = self.client_for(self.teacher)
        for raw in (0, -1, "2", True, None):
            response = client.post(
                f"/api/raster/drafts/{draft.pk}/revert/",
                {"revision": raw, "base_revision": 1},
                format="json",
            )
            self.assertEqual(response.status_code, 400)

    def test_revision_detail_missing_returns_404(self):
        draft = self.draft_obj(self.create_draft())
        response = self.client_for(self.teacher).get(
            f"/api/raster/drafts/{draft.pk}/revisions/99/"
        )
        self.assertEqual(response.status_code, 404)

    def test_save_after_validation_marks_validation_stale(self):
        draft = self.draft_obj(self.create_draft(edited_graph=solved_graph()))
        client = self.client_for(self.teacher)
        validated = client.post(f"/api/raster/drafts/{draft.pk}/validate/", {}, format="json")
        self.assertEqual(validated.data["draft"]["status"], RasterReviewDraft.STATUS_READY_FOR_REVIEW)
        graph = solved_graph()
        graph["components"][2]["value"] = "3k"
        saved = client.post(
            f"/api/raster/drafts/{draft.pk}/save/",
            {"edited_graph": graph, "base_revision": 1, "kind": "manual"},
            format="json",
        )
        self.assertEqual(saved.status_code, 200)
        detail = saved.data["draft"]
        self.assertEqual(detail["status"], RasterReviewDraft.STATUS_EDITING)
        self.assertEqual(detail["validated_revision"], 0)
        self.assertFalse(detail["validation_fresh"])
        self.assertEqual(detail["validation"], {})


class RasterDraftValidationTests(RasterReviewBaseMixin, TestCase):
    def validate_graph(self, figure=None, graph=None, simulate=True):
        return raster_review.validate_edited_graph(
            figure or minimal_figure(), graph if graph is not None else solved_graph(), simulate=simulate
        )

    def codes(self, result):
        return {error["code"] for error in result["errors"]}

    def test_validation_accepts_complete_clean_graph_and_simulates(self):
        result = self.validate_graph()
        self.assertTrue(result["ok"], result["errors"])
        self.assertEqual(result["netlist"], "V1 in 0 5\nR1 in out 1k\nR2 out 0 2k")
        self.assertEqual(result["config"]["output"], "out")
        self.assertTrue(result["checks"]["simulation_ok"])
        self.assertIsNotNone(result["simulation_summary"])
        self.assertIn("does not verify electrical correctness", result["disclaimer"])
        self.assertTrue(result["warnings"] == [] or isinstance(result["warnings"], list))

    def test_validation_reports_missing_values_and_missing_pins(self):
        graph = raster_review.default_edited_graph(minimal_figure())
        result = self.validate_graph(graph=graph)
        self.assertFalse(result["ok"])
        codes = self.codes(result)
        self.assertIn("missing_value", codes)
        self.assertIn("missing_pin", codes)
        self.assertIn("no_ground", codes)
        self.assertIn("invalid_output", codes)
        self.assertFalse(result["checks"]["simulation_ran"])

    def test_validation_reports_invalid_net_names(self):
        graph = solved_graph()
        graph["components"][1]["pins"][0]["net"] = "bad net"
        result = self.validate_graph(graph=graph)
        self.assertIn("invalid_connection", self.codes(result))

    def test_validation_reports_duplicate_ids_and_prefix_mismatch(self):
        graph = solved_graph()
        graph["components"][2]["id"] = "R1"
        result = self.validate_graph(graph=graph)
        self.assertIn("duplicate_component", self.codes(result))
        graph2 = solved_graph()
        graph2["components"][1]["id"] = "C1"
        graph2["components"][1]["kind"] = "R"
        result2 = self.validate_graph(graph=graph2)
        self.assertIn("invalid_component", self.codes(result2))

    def test_validation_reports_unsupported_kind_and_invalid_id(self):
        graph = solved_graph()
        graph["components"][0]["kind"] = "X"
        result = self.validate_graph(graph=graph)
        self.assertIn("invalid_component", self.codes(result))
        graph2 = solved_graph()
        graph2["components"][0]["id"] = "BAD ID"
        result2 = self.validate_graph(graph=graph2)
        self.assertIn("invalid_component", self.codes(result2))

    def test_validation_reports_invalid_passive_value_and_model(self):
        graph = solved_graph()
        graph["components"][1]["value"] = "not-a-number"
        result = self.validate_graph(graph=graph)
        self.assertIn("invalid_value", self.codes(result))
        graph2 = solved_graph()
        graph2["components"][1]["kind"] = "D"
        graph2["components"][1]["id"] = "D1"
        graph2["components"][1]["type"] = "diode"
        graph2["components"][1]["value"] = "BOGUS"
        result2 = self.validate_graph(graph=graph2)
        self.assertIn("invalid_model", self.codes(result2))

    def test_validation_accepts_supported_diode_model(self):
        graph = solved_graph()
        graph["components"][1]["kind"] = "D"
        graph["components"][1]["id"] = "D1"
        graph["components"][1]["type"] = "diode"
        graph["components"][1]["value"] = "D1N4148"
        result = self.validate_graph(graph=graph)
        self.assertTrue(result["ok"], result["errors"])

    def test_validation_reports_missing_and_invalid_source_output(self):
        graph = solved_graph()
        graph["checkConfig"]["source"] = "R1"
        result = self.validate_graph(graph=graph)
        self.assertIn("missing_source", self.codes(result))
        graph2 = solved_graph()
        graph2["checkConfig"]["output"] = "missing_net"
        result2 = self.validate_graph(graph=graph2)
        self.assertIn("invalid_output", self.codes(result2))
        graph3 = solved_graph()
        graph3["checkConfig"]["output"] = "0"
        result3 = self.validate_graph(graph=graph3)
        self.assertIn("invalid_output", self.codes(result3))

    def test_validation_reports_invalid_config_frequency_amplitude_waveform(self):
        graph = solved_graph()
        graph["checkConfig"]["frequency"] = "0"
        graph["checkConfig"]["amplitude"] = "-2"
        graph["checkConfig"]["waveform"] = "saw"
        result = self.validate_graph(graph=graph)
        self.assertGreaterEqual(sum(1 for e in result["errors"] if e["code"] == "invalid_config"), 1)
        self.assertEqual(sum(1 for e in result["errors"] if e["code"] == "invalid_config"), 3)

    def test_validation_requires_ground_node(self):
        graph = solved_graph()
        graph["components"][0]["pins"][1]["net"] = "neg"
        graph["components"][2]["pins"][1]["net"] = "neg"
        result = self.validate_graph(graph=graph)
        self.assertIn("no_ground", self.codes(result))

    def test_validation_requires_ambiguous_pin_confirmation_for_flagged_components(self):
        fig = minimal_figure(flags=True, unknowns=[
            {"kind": "unsupported_active_symbol", "message": "R1: verify pins.", "component": "R1"}
        ])
        result = self.validate_graph(fig, solved_graph())
        self.assertFalse(result["ok"])
        ambiguous = [e for e in result["errors"] if e["code"] == "ambiguous_pin"]
        self.assertTrue(ambiguous)
        self.assertTrue(any(e.get("component") == "R1" for e in ambiguous))
        self.assertTrue(any(e.get("component") == "V1" for e in ambiguous))

    def test_validation_passes_when_flagged_components_are_confirmed(self):
        fig = minimal_figure(flags=True)
        graph = solved_graph()
        for comp in graph["components"]:
            comp["confirmations"] = {"orientation": True, "pin_order": True, "polarity": True}
        result = self.validate_graph(fig, graph)
        self.assertTrue(result["ok"], result["errors"])

    def test_validation_requires_ground_confirmation_for_ground_contact_unknown(self):
        fig = minimal_figure(flags=True, unknowns=[
            {"kind": "ground_contact", "message": "G1 (ground): no reliable contact found."}
        ])
        graph = solved_graph()
        for comp in graph["components"]:
            comp["confirmations"] = {"orientation": True, "pin_order": True, "polarity": True}
        result = self.validate_graph(fig, graph)
        self.assertIn("ambiguous_ground", self.codes(result))
        graph["confirmations"]["ground"] = True
        result2 = self.validate_graph(fig, graph)
        self.assertTrue(result2["ok"], result2["errors"])

    def test_validation_requires_junction_confirmation_for_ambiguous_junction_unknown(self):
        fig = minimal_figure(flags=True, unknowns=[
            {"kind": "ambiguous_pin_junction", "message": "1 pin touches multiple disconnected wires."}
        ])
        graph = solved_graph()
        for comp in graph["components"]:
            comp["confirmations"] = {"orientation": True, "pin_order": True, "polarity": True}
        result = self.validate_graph(fig, graph)
        self.assertIn("ambiguous_junction", self.codes(result))
        graph["confirmations"]["junction"] = True
        self.assertTrue(self.validate_graph(fig, graph)["ok"])

    def test_validation_requires_generic_review_confirmation_for_other_unknown(self):
        fig = minimal_figure(flags=True, unknowns=[
            {"kind": "custom_mystery", "message": "Unusual raster note.", "component": "R1"}
        ])
        graph = solved_graph()
        for comp in graph["components"]:
            comp["confirmations"] = {"orientation": True, "pin_order": True, "polarity": True}
        result = self.validate_graph(fig, graph)
        self.assertIn("missing_confirmation", self.codes(result))
        graph["confirmations"]["reviewed"] = True
        self.assertTrue(self.validate_graph(fig, graph)["ok"])

    def test_validation_rejects_editing_unknown_original_component(self):
        graph = solved_graph()
        graph["components"][1]["original_id"] = "R99"
        result = self.validate_graph(graph=graph)
        self.assertIn("invalid_component", self.codes(result))

    def test_validation_rejects_duplicate_original_mapping(self):
        graph = solved_graph()
        graph["components"][2]["original_id"] = "R1"
        result = self.validate_graph(graph=graph)
        self.assertIn("duplicate_component", self.codes(result))

    def test_validation_allows_deleting_unreliable_component(self):
        fig = minimal_figure(flags=True)
        graph = solved_graph()
        graph["components"] = graph["components"][:2]
        graph["components"][0]["confirmations"] = {"orientation": True, "pin_order": True, "polarity": True}
        graph["components"][1]["confirmations"] = {"orientation": True, "pin_order": True, "polarity": True}
        result = self.validate_graph(fig, graph)
        self.assertTrue(result["ok"], result["errors"])

    def test_validation_allows_added_component_and_validates_it(self):
        graph = solved_graph()
        graph["components"].append({
            "original_id": None,
            "symbol_index": 99,
            "added": True,
            "id": "R3",
            "kind": "R",
            "type": "resistor",
            "value": "1k",
            "pins": [
                {"label": "Terminal A", "net": "out"},
                {"label": "Terminal B", "net": "0"},
            ],
            "confirmations": {"orientation": False, "pin_order": False, "polarity": False},
        })
        result = self.validate_graph(graph=graph)
        self.assertTrue(result["ok"], result["errors"])
        self.assertIn("R3 out 0 1k", result["netlist"])

    def test_validation_rejects_empty_components_and_too_many_components(self):
        graph = solved_graph()
        graph["components"] = []
        result = self.validate_graph(graph=graph)
        self.assertIn("no_components", self.codes(result))
        many = solved_graph()
        many["components"] = [deepcopy(many["components"][1]) for _ in range(46)]
        result2 = raster_review.validate_edited_graph(minimal_figure(), many, simulate=False)
        self.assertIn("too_many_components", self.codes(result2))

    def test_validation_rejects_extra_pins(self):
        graph = solved_graph()
        graph["components"][1]["pins"].append({"label": "Extra", "net": "x"})
        result = self.validate_graph(graph=graph)
        self.assertIn("invalid_connection", self.codes(result))

    def test_validation_simulation_failure_produces_simulation_failed(self):
        with patch.object(raster_review.spice.SpiceRunner, "run", side_effect=ValueError("sim boom")):
            result = self.validate_graph()
        self.assertFalse(result["ok"])
        self.assertIn("simulation_failed", self.codes(result))
        self.assertFalse(result["checks"]["simulation_ok"])

    def test_validation_structural_errors_skip_simulation(self):
        graph = raster_review.default_edited_graph(minimal_figure())
        with patch.object(raster_review.spice.SpiceRunner, "run", side_effect=AssertionError("must not run")):
            result = self.validate_graph(graph=graph)
        self.assertFalse(result["ok"])
        self.assertFalse(result["checks"]["simulation_ran"])

    def test_validation_parse_failure_reports_invalid_netlist(self):
        graph = solved_graph()
        graph["components"][1]["kind"] = "R"
        graph["components"][1]["value"] = "1k"
        with patch.object(raster_review.spice, "parse", side_effect=ValueError("bad parse")):
            result = self.validate_graph(graph=graph)
        self.assertIn("invalid_netlist", self.codes(result))

    def test_validate_api_transitions_status_to_ready_or_validation_required(self):
        draft = self.draft_obj(self.create_draft(edited_graph=solved_graph()))
        client = self.client_for(self.teacher)
        ok = client.post(f"/api/raster/drafts/{draft.pk}/validate/", {}, format="json")
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.data["status"], RasterReviewDraft.STATUS_READY_FOR_REVIEW)
        self.assertTrue(ok.data["validation"]["ok"])
        draft.refresh_from_db()
        self.assertEqual(draft.validated_revision, draft.revision)
        self.assertTrue(draft.revisions.get(number=draft.revision).validation["ok"])
        graph = solved_graph()
        graph["components"][0]["value"] = "9"
        saved = client.post(
            f"/api/raster/drafts/{draft.pk}/save/",
            {"edited_graph": graph, "base_revision": draft.revision, "kind": "manual"},
            format="json",
        )
        self.assertEqual(saved.status_code, 200)
        graph2 = deepcopy(graph)
        graph2["components"][1]["value"] = "?"
        client.post(
            f"/api/raster/drafts/{draft.pk}/save/",
            {"edited_graph": graph2, "base_revision": saved.data["revision"], "kind": "manual"},
            format="json",
        )
        bad = client.post(f"/api/raster/drafts/{draft.pk}/validate/", {}, format="json")
        self.assertEqual(bad.status_code, 200)
        self.assertEqual(bad.data["status"], RasterReviewDraft.STATUS_VALIDATION_REQUIRED)
        self.assertFalse(bad.data["validation"]["ok"])

    def test_validate_api_conflict_base_revision(self):
        draft = self.draft_obj(self.create_draft(edited_graph=solved_graph()))
        response = self.client_for(self.teacher).post(
            f"/api/raster/drafts/{draft.pk}/validate/", {"base_revision": 99}, format="json"
        )
        self.assertEqual(response.status_code, 409)
        draft.refresh_from_db()
        self.assertEqual(draft.validated_revision, 0)


class RasterDraftApprovalTests(RasterReviewBaseMixin, TestCase):
    def ready_draft(self):
        draft = self.draft_obj(self.create_draft(edited_graph=solved_graph()))
        response = self.client_for(self.teacher).post(
            f"/api/raster/drafts/{draft.pk}/validate/", {}, format="json"
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["status"], RasterReviewDraft.STATUS_READY_FOR_REVIEW)
        draft.refresh_from_db()
        return draft

    def test_approval_requires_explicit_flags(self):
        draft = self.ready_draft()
        client = self.client_for(self.teacher)
        for payload in ({}, {"approve": True}, {"confirm_reviewed": True}, {"approve": False, "confirm_reviewed": True}):
            response = client.post(f"/api/raster/drafts/{draft.pk}/approve/", payload, format="json")
            self.assertEqual(response.status_code, 400)
            draft.refresh_from_db()
            self.assertNotEqual(draft.status, RasterReviewDraft.STATUS_INSTRUCTOR_APPROVED)

    def test_approval_blocked_before_validation(self):
        draft = self.draft_obj(self.create_draft(edited_graph=solved_graph()))
        response = self.client_for(self.teacher).post(
            f"/api/raster/drafts/{draft.pk}/approve/",
            {"approve": True, "confirm_reviewed": True},
            format="json",
        )
        self.assertEqual(response.status_code, 409)
        draft.refresh_from_db()
        self.assertEqual(draft.status, RasterReviewDraft.STATUS_EDITING)
        self.assertIsNone(draft.approved_at)

    def test_approval_blocked_when_validation_failed(self):
        draft = self.draft_obj(self.create_draft())
        client = self.client_for(self.teacher)
        client.post(f"/api/raster/drafts/{draft.pk}/validate/", {}, format="json")
        draft.refresh_from_db()
        self.assertEqual(draft.status, RasterReviewDraft.STATUS_VALIDATION_REQUIRED)
        response = client.post(
            f"/api/raster/drafts/{draft.pk}/approve/",
            {"approve": True, "confirm_reviewed": True},
            format="json",
        )
        self.assertEqual(response.status_code, 409)
        draft.refresh_from_db()
        self.assertNotEqual(draft.status, RasterReviewDraft.STATUS_INSTRUCTOR_APPROVED)

    def test_approval_revalidates_backend_and_blocks_if_validation_now_fails(self):
        draft = self.ready_draft()
        with patch.object(raster_review.spice.SpiceRunner, "run", side_effect=ValueError("late failure")):
            response = self.client_for(self.teacher).post(
                f"/api/raster/drafts/{draft.pk}/approve/",
                {"approve": True, "confirm_reviewed": True},
                format="json",
            )
        self.assertEqual(response.status_code, 409)
        draft.refresh_from_db()
        self.assertEqual(draft.status, RasterReviewDraft.STATUS_VALIDATION_REQUIRED)
        self.assertIsNone(draft.approved_at)
        self.assertEqual(draft.approved_payload, {})

    def test_approval_success_sets_fields_payload_and_revision_audit(self):
        draft = self.ready_draft()
        response = self.client_for(self.teacher).post(
            f"/api/raster/drafts/{draft.pk}/approve/",
            {"approve": True, "confirm_reviewed": True, "note": "Checked against handout"},
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data["approved"])
        self.assertFalse(response.data["already_approved"])
        draft.refresh_from_db()
        self.assertEqual(draft.status, RasterReviewDraft.STATUS_INSTRUCTOR_APPROVED)
        self.assertEqual(draft.approved_by, self.teacher)
        self.assertEqual(draft.approved_revision, draft.revision)
        self.assertIsNotNone(draft.approved_at)
        self.assertTrue(draft.approved_payload)
        self.assertTrue(draft.revisions.get(number=draft.revision).approved)
        detail = response.data["draft"]
        self.assertFalse(detail["can_approve"])
        self.assertEqual(detail["approved_by"], self.teacher.username)
        self.assertEqual(detail["review_payload"]["schema"], "scopesense.raster_review_payload/1")

    def test_approval_idempotent_for_already_approved_current_revision(self):
        draft = self.ready_draft()
        client = self.client_for(self.teacher)
        first = client.post(
            f"/api/raster/drafts/{draft.pk}/approve/",
            {"approve": True, "confirm_reviewed": True},
            format="json",
        )
        second = client.post(
            f"/api/raster/drafts/{draft.pk}/approve/",
            {"approve": True, "confirm_reviewed": True},
            format="json",
        )
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertTrue(second.data["already_approved"])
        self.assertEqual(second.data["draft"]["revision"], first.data["draft"]["revision"])

    def test_approval_conflict_with_stale_base_revision(self):
        draft = self.ready_draft()
        response = self.client_for(self.teacher).post(
            f"/api/raster/drafts/{draft.pk}/approve/",
            {"approve": True, "confirm_reviewed": True, "base_revision": 99},
            format="json",
        )
        self.assertEqual(response.status_code, 409)
        draft.refresh_from_db()
        self.assertNotEqual(draft.status, RasterReviewDraft.STATUS_INSTRUCTOR_APPROVED)

    def test_editing_after_approval_clears_approval_and_requires_revalidation(self):
        draft = self.ready_draft()
        client = self.client_for(self.teacher)
        approved = client.post(
            f"/api/raster/drafts/{draft.pk}/approve/",
            {"approve": True, "confirm_reviewed": True},
            format="json",
        )
        self.assertEqual(approved.status_code, 200)
        graph = solved_graph()
        graph["components"][2]["value"] = "3k"
        saved = client.post(
            f"/api/raster/drafts/{draft.pk}/save/",
            {"edited_graph": graph, "base_revision": draft.revision, "kind": "manual"},
            format="json",
        )
        self.assertEqual(saved.status_code, 200)
        draft.refresh_from_db()
        self.assertEqual(draft.status, RasterReviewDraft.STATUS_EDITING)
        self.assertIsNone(draft.approved_by)
        self.assertIsNone(draft.approved_at)
        self.assertIsNone(draft.approved_revision)
        self.assertEqual(draft.approved_payload, {})
        self.assertFalse(draft.revisions.get(number=draft.revision).approved)

    def test_approval_does_not_auto_create_experiments_or_assignments(self):
        draft = self.ready_draft()
        before_exp = Experiment.objects.count()
        before_assign = LabAssignment.objects.count()
        response = self.client_for(self.teacher).post(
            f"/api/raster/drafts/{draft.pk}/approve/",
            {"approve": True, "confirm_reviewed": True},
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Experiment.objects.count(), before_exp)
        self.assertEqual(LabAssignment.objects.count(), before_assign)
        self.assertEqual(draft.revisions.get(number=draft.revision).approved, True)

    def test_approval_payload_contains_section_assignment_and_approval_metadata(self):
        draft = self.ready_draft()
        response = self.client_for(self.teacher).post(
            f"/api/raster/drafts/{draft.pk}/approve/",
            {"approve": True, "confirm_reviewed": True},
            format="json",
        )
        payload = response.data["review_payload"]
        self.assertEqual(payload["schema"], "scopesense.raster_review_payload/1")
        self.assertEqual(payload["draft_id"], draft.pk)
        self.assertEqual(payload["revision"], draft.revision)
        self.assertEqual(payload["source_fingerprint"], draft.source_fingerprint)
        self.assertEqual(payload["figure_identity"], draft.figure_identity)
        self.assertIn("V1 in 0 5", payload["netlist"])
        self.assertEqual(payload["config"]["output"], "out")
        self.assertEqual(payload["approval"]["approved_by"], self.teacher.username)
        self.assertTrue(payload["approval"]["confirmed_reviewed"])
        self.assertEqual(payload["review_payload"]["netlist"], payload["netlist"])
        self.assertEqual(payload["review_payload"]["page"], draft.page)
        self.assertEqual(payload["assignment_payload"]["sections"][0]["netlist"], payload["netlist"])
        self.assertIn("import_key", payload["assignment_payload"])
        self.assertNotIn("published", payload["assignment_payload"])

    def test_approved_payload_transfers_to_normal_assignment_creation_flow(self):
        draft = self.ready_draft()
        client = self.client_for(self.teacher)
        approved = client.post(
            f"/api/raster/drafts/{draft.pk}/approve/",
            {"approve": True, "confirm_reviewed": True},
            format="json",
        )
        assignment_payload = approved.data["review_payload"]["assignment_payload"]
        created = client.post("/api/assignments/create/", assignment_payload, format="json")
        self.assertEqual(created.status_code, 200, created.data)
        self.assertFalse(created.data["published"])
        group = LabAssignment.objects.get(pk=created.data["id"])
        self.assertEqual(group.author, self.teacher)
        self.assertFalse(group.published)
        self.assertEqual(group.sections.count(), 1)
        section = group.sections.first()
        self.assertTrue(section.experiment.netlist)
        self.assertIn("V1 in 0 5", section.experiment.netlist)
        self.assertTrue(section.experiment.simulation)
        self.assertFalse(section.experiment.published)
        duplicate = client.post("/api/assignments/create/", assignment_payload, format="json")
        self.assertEqual(duplicate.status_code, 200)
        self.assertTrue(duplicate.data["duplicate"])
        self.assertEqual(LabAssignment.objects.filter(title=group.title).count(), 1)

    def test_transfer_to_assignment_exam_mode_stays_unpublished_and_hidden_from_students(self):
        draft = self.ready_draft()
        client = self.client_for(self.teacher)
        approved = client.post(
            f"/api/raster/drafts/{draft.pk}/approve/",
            {"approve": True, "confirm_reviewed": True},
            format="json",
        )
        assignment_payload = deepcopy(approved.data["review_payload"]["assignment_payload"])
        assignment_payload["mode"] = "exam"
        assignment_payload["policy"] = {"ai_mode": "disabled", "max_hints": 0, "hide_expected": True}
        created = client.post("/api/assignments/create/", assignment_payload, format="json")
        self.assertEqual(created.status_code, 200)
        group = LabAssignment.objects.get(pk=created.data["id"])
        self.assertEqual(group.mode, "exam")
        self.assertFalse(group.published)
        student_client = self.client_for(self.student)
        listing = student_client.get("/api/assignments/")
        self.assertEqual(listing.status_code, 200)
        self.assertEqual(listing.data["items"], [])
        detail = student_client.get(f"/api/assignments/{group.pk}/")
        self.assertEqual(detail.status_code, 404)

    def test_review_payload_endpoint_only_after_approval(self):
        draft = self.ready_draft()
        client = self.client_for(self.teacher)
        before = client.get(f"/api/raster/drafts/{draft.pk}/review-payload/")
        self.assertEqual(before.status_code, 409)
        approved = client.post(
            f"/api/raster/drafts/{draft.pk}/approve/",
            {"approve": True, "confirm_reviewed": True},
            format="json",
        )
        self.assertEqual(approved.status_code, 200)
        after = client.get(f"/api/raster/drafts/{draft.pk}/review-payload/")
        self.assertEqual(after.status_code, 200)
        self.assertEqual(after.data["review_payload"]["draft_id"], draft.pk)
        self.assertEqual(
            after.data["assignment_payload"]["sections"][0]["netlist"],
            approved.data["review_payload"]["netlist"],
        )

    def test_approved_draft_detail_includes_review_payload_and_approval_metadata(self):
        draft = self.ready_draft()
        client = self.client_for(self.teacher)
        client.post(
            f"/api/raster/drafts/{draft.pk}/approve/",
            {"approve": True, "confirm_reviewed": True},
            format="json",
        )
        detail = client.get(f"/api/raster/drafts/{draft.pk}/")
        self.assertEqual(detail.status_code, 200)
        payload = detail.data["draft"]
        self.assertEqual(payload["status"], RasterReviewDraft.STATUS_INSTRUCTOR_APPROVED)
        self.assertEqual(payload["review_payload"]["schema"], "scopesense.raster_review_payload/1")
        self.assertEqual(payload["approved_revision"], draft.revision)


class RasterDraftIsolationAndSecurityTests(RasterReviewBaseMixin, TestCase):
    def ready_owned_draft(self, owner=None):
        client = self.client_for(owner or self.teacher)
        figure = minimal_figure()
        response = client.post(
            "/api/raster/drafts/",
            register_payload(figure, edited_graph=solved_graph()),
            format="json",
        )
        pk = response.data["draft"]["id"]
        client.post(f"/api/raster/drafts/{pk}/validate/", {}, format="json")
        return RasterReviewDraft.objects.get(pk=pk)

    def test_unauthenticated_requests_are_rejected(self):
        draft = self.ready_owned_draft()
        client = APIClient()
        requests = [
            ("get", "/api/raster/drafts/", None),
            ("post", "/api/raster/drafts/", register_payload(minimal_figure())),
            ("get", f"/api/raster/drafts/{draft.pk}/", None),
            ("post", f"/api/raster/drafts/{draft.pk}/save/", {"edited_graph": solved_graph(), "base_revision": 1}),
            ("post", f"/api/raster/drafts/{draft.pk}/validate/", {}),
            ("post", f"/api/raster/drafts/{draft.pk}/approve/", {"approve": True, "confirm_reviewed": True}),
            ("post", f"/api/raster/drafts/{draft.pk}/revert/", {"revision": 1, "base_revision": 1}),
            ("get", f"/api/raster/drafts/{draft.pk}/revisions/", None),
            ("get", f"/api/raster/drafts/{draft.pk}/diff/", None),
            ("get", f"/api/raster/drafts/{draft.pk}/review-payload/", None),
        ]
        for method, url, data in requests:
            response = getattr(client, method)(url, data or {}, format="json") if method == "post" else getattr(client, method)(url)
            self.assertEqual(response.status_code, 401, f"{method} {url}")

    def test_fingerprint_endpoint_requires_authentication_and_staff(self):
        pdf = source_fixture("raster-3.pdf")
        anon = APIClient().post(
            "/api/raster/fingerprint/",
            {"file": SimpleUploadedFile("raster-3.pdf", pdf, content_type="application/pdf")},
            format="multipart",
        )
        self.assertEqual(anon.status_code, 401)
        student = self.client_for(self.student).post(
            "/api/raster/fingerprint/",
            {"file": SimpleUploadedFile("raster-3.pdf", pdf, content_type="application/pdf")},
            format="multipart",
        )
        self.assertEqual(student.status_code, 403)

    def test_student_is_denied_all_raster_draft_endpoints_without_data_leak(self):
        draft = self.ready_owned_draft()
        secret = "SECRET_NETLIST_V1 in 0 5"
        draft.title = "Secret raster title"
        draft.save(update_fields=["title"])
        client = self.client_for(self.student)
        requests = [
            ("get", "/api/raster/drafts/", None),
            ("post", "/api/raster/drafts/", register_payload(minimal_figure())),
            ("get", f"/api/raster/drafts/{draft.pk}/", None),
            ("post", f"/api/raster/drafts/{draft.pk}/save/", {"edited_graph": solved_graph(), "base_revision": draft.revision}),
            ("post", f"/api/raster/drafts/{draft.pk}/validate/", {}),
            ("post", f"/api/raster/drafts/{draft.pk}/approve/", {"approve": True, "confirm_reviewed": True}),
            ("post", f"/api/raster/drafts/{draft.pk}/revert/", {"revision": 1, "base_revision": draft.revision}),
            ("get", f"/api/raster/drafts/{draft.pk}/revisions/", None),
            ("get", f"/api/raster/drafts/{draft.pk}/revisions/1/", None),
            ("get", f"/api/raster/drafts/{draft.pk}/diff/", None),
            ("get", f"/api/raster/drafts/{draft.pk}/review-payload/", None),
            ("post", "/api/raster/fingerprint/", {}),
        ]
        for method, url, data in requests:
            response = getattr(client, method)(url, data or {}, format="json") if method == "post" else getattr(client, method)(url)
            self.assertEqual(response.status_code, 403, f"{method} {url}")
            body = response.content.decode("utf-8", errors="ignore")
            self.assertNotIn(draft.title, body)
            self.assertNotIn(draft.source_fingerprint, body)
            self.assertNotIn(secret, body)
            self.assertNotIn("V1 in 0 5", body)

    def test_student_cannot_approve_and_draft_remains_unapproved(self):
        draft = self.ready_owned_draft()
        response = self.client_for(self.student).post(
            f"/api/raster/drafts/{draft.pk}/approve/",
            {"approve": True, "confirm_reviewed": True},
            format="json",
        )
        self.assertEqual(response.status_code, 403)
        draft.refresh_from_db()
        self.assertEqual(draft.status, RasterReviewDraft.STATUS_READY_FOR_REVIEW)
        self.assertIsNone(draft.approved_by)

    def test_other_teacher_list_is_isolated_and_search_does_not_leak(self):
        draft = self.ready_owned_draft(self.teacher)
        client2 = self.client_for(self.teacher2)
        listing = client2.get("/api/raster/drafts/")
        self.assertEqual(listing.status_code, 200)
        self.assertEqual(listing.data["items"], [])
        self.assertEqual(listing.data["total"], 0)
        filtered = client2.get("/api/raster/drafts/?q=Secret&status=ready_for_review")
        self.assertEqual(filtered.status_code, 200)
        self.assertEqual(filtered.data["items"], [])
        self.assertNotIn(str(draft.pk), filtered.content.decode())

    def test_other_teacher_gets_404_without_data_for_every_owned_operation(self):
        draft = self.ready_owned_draft(self.teacher)
        client2 = self.client_for(self.teacher2)
        requests = [
            ("get", f"/api/raster/drafts/{draft.pk}/", None),
            ("post", f"/api/raster/drafts/{draft.pk}/save/", {"edited_graph": solved_graph(), "base_revision": draft.revision}),
            ("post", f"/api/raster/drafts/{draft.pk}/validate/", {}),
            ("post", f"/api/raster/drafts/{draft.pk}/approve/", {"approve": True, "confirm_reviewed": True}),
            ("post", f"/api/raster/drafts/{draft.pk}/revert/", {"revision": 1, "base_revision": draft.revision}),
            ("get", f"/api/raster/drafts/{draft.pk}/revisions/", None),
            ("get", f"/api/raster/drafts/{draft.pk}/revisions/1/", None),
            ("get", f"/api/raster/drafts/{draft.pk}/diff/", None),
            ("get", f"/api/raster/drafts/{draft.pk}/review-payload/", None),
        ]
        for method, url, data in requests:
            response = getattr(client2, method)(url, data or {}, format="json") if method == "post" else getattr(client2, method)(url)
            self.assertEqual(response.status_code, 404, f"{method} {url}")
            body = response.content.decode("utf-8", errors="ignore")
            self.assertNotIn(draft.title, body)
            self.assertNotIn(draft.source_fingerprint, body)
            self.assertNotIn("V1 in 0 5", body)
        draft.refresh_from_db()
        self.assertEqual(draft.status, RasterReviewDraft.STATUS_READY_FOR_REVIEW)

    def test_other_teacher_cannot_approve_ready_draft(self):
        draft = self.ready_owned_draft(self.teacher)
        response = self.client_for(self.teacher2).post(
            f"/api/raster/drafts/{draft.pk}/approve/",
            {"approve": True, "confirm_reviewed": True},
            format="json",
        )
        self.assertEqual(response.status_code, 404)
        draft.refresh_from_db()
        self.assertEqual(draft.status, RasterReviewDraft.STATUS_READY_FOR_REVIEW)
        self.assertIsNone(draft.approved_by)

    def test_same_fingerprint_for_two_teachers_creates_separate_revisions_and_payloads(self):
        fig = minimal_figure()
        r1 = self.client_for(self.teacher).post(
            "/api/raster/drafts/", register_payload(fig, fingerprint="b" * 64), format="json"
        )
        r2 = self.client_for(self.teacher2).post(
            "/api/raster/drafts/", register_payload(fig, fingerprint="b" * 64), format="json"
        )
        d1 = RasterReviewDraft.objects.get(pk=r1.data["draft"]["id"])
        d2 = RasterReviewDraft.objects.get(pk=r2.data["draft"]["id"])
        self.assertNotEqual(d1.pk, d2.pk)
        self.assertEqual(d1.author, self.teacher)
        self.assertEqual(d2.author, self.teacher2)
        # Saving one teacher's draft never changes the other's revision or graph.
        self.client_for(self.teacher).post(
            f"/api/raster/drafts/{d1.pk}/save/",
            {"edited_graph": solved_graph(), "base_revision": 1, "kind": "manual"},
            format="json",
        )
        d2.refresh_from_db()
        self.assertEqual(d2.revision, 1)
        self.assertEqual(d2.edited_graph, raster_review.default_edited_graph(fig))

    def test_missing_draft_id_returns_404(self):
        client = self.client_for(self.teacher)
        for url in (
            "/api/raster/drafts/99999/",
            "/api/raster/drafts/99999/revisions/",
            "/api/raster/drafts/99999/diff/",
            "/api/raster/drafts/99999/review-payload/",
        ):
            self.assertEqual(client.get(url).status_code, 404)
        self.assertEqual(
            client.post("/api/raster/drafts/99999/save/", {"edited_graph": solved_graph(), "base_revision": 1}, format="json").status_code,
            404,
        )

    def test_fingerprint_endpoint_computes_real_pdf_sha256(self):
        pdf = source_fixture("raster-3.pdf")
        response = self.client_for(self.teacher).post(
            "/api/raster/fingerprint/",
            {"file": SimpleUploadedFile("raster-3.pdf", pdf, content_type="application/pdf")},
            format="multipart",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["fingerprint"], hashlib.sha256(pdf).hexdigest())
        self.assertEqual(response.data["name"], "raster-3.pdf")
        self.assertEqual(response.data["size"], len(pdf))

    def test_fingerprint_endpoint_rejects_missing_and_non_pdf_files(self):
        client = self.client_for(self.teacher)
        missing = client.post("/api/raster/fingerprint/", {}, format="multipart")
        self.assertEqual(missing.status_code, 400)
        text = client.post(
            "/api/raster/fingerprint/",
            {"file": SimpleUploadedFile("notes.txt", b"hello", content_type="text/plain")},
            format="multipart",
        )
        self.assertEqual(text.status_code, 400)

    def test_student_cannot_see_approved_draft_data_in_labs_or_assignments(self):
        draft = self.ready_owned_draft(self.teacher)
        self.client_for(self.teacher).post(
            f"/api/raster/drafts/{draft.pk}/approve/",
            {"approve": True, "confirm_reviewed": True},
            format="json",
        )
        student = self.client_for(self.student)
        labs = student.get("/api/labs/")
        self.assertEqual(labs.status_code, 200)
        self.assertEqual(labs.data["items"], [])
        assignments = student.get("/api/assignments/")
        self.assertEqual(assignments.status_code, 200)
        self.assertEqual(assignments.data["items"], [])
        validation = student.get("/api/validation/")
        self.assertEqual(validation.status_code, 200)
        validation_body = validation.content.decode("utf-8", errors="ignore")
        self.assertNotIn(draft.title, validation_body)
        self.assertNotIn(draft.source_fingerprint, validation_body)
        self.assertNotIn("V1 in 0 5", validation_body)

    def test_write_endpoints_reject_wrong_http_methods(self):
        draft = self.draft_obj(self.create_draft())
        client = self.client_for(self.teacher)
        self.assertEqual(client.get(f"/api/raster/drafts/{draft.pk}/save/").status_code, 405)
        self.assertEqual(client.get(f"/api/raster/drafts/{draft.pk}/validate/").status_code, 405)
        self.assertEqual(client.get(f"/api/raster/drafts/{draft.pk}/approve/").status_code, 405)
        self.assertEqual(client.post(f"/api/raster/drafts/{draft.pk}/revisions/", {}, format="json").status_code, 405)
        self.assertEqual(client.delete(f"/api/raster/drafts/{draft.pk}/").status_code, 405)


class RasterDraftListSearchDiffTests(RasterReviewBaseMixin, TestCase):
    def make_many(self, count=20, owner=None):
        client = self.client_for(owner or self.teacher)
        ids = []
        for index in range(count):
            figure = minimal_figure(identity=f"fig-{index + 1:02d}", page=1 + index // 5)
            graph = solved_graph()
            if index % 3 == 0:
                payload = register_payload(figure, fingerprint=("c" if index % 2 else "d") * 64, title=f"Amplifier {index + 1:02d}")
                response = client.post("/api/raster/drafts/", payload, format="json")
                ids.append(response.data["draft"]["id"])
            else:
                payload = register_payload(figure, fingerprint=("c" if index % 2 else "d") * 64, title=f"Amplifier {index + 1:02d}", edited_graph=graph)
                response = client.post("/api/raster/drafts/", payload, format="json")
                ids.append(response.data["draft"]["id"])
        return ids

    def test_list_returns_owner_drafts_with_status_counts_and_completion(self):
        ids = self.make_many(5)
        first = RasterReviewDraft.objects.get(pk=ids[1])
        self.client_for(self.teacher).post(f"/api/raster/drafts/{first.pk}/validate/", {}, format="json")
        self.client_for(self.teacher).post(
            f"/api/raster/drafts/{first.pk}/approve/",
            {"approve": True, "confirm_reviewed": True},
            format="json",
        )
        response = self.client_for(self.teacher).get("/api/raster/drafts/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["total"], 5)
        self.assertEqual(response.data["counts"]["incomplete"], 2)
        self.assertEqual(response.data["counts"]["editing"], 2)
        self.assertEqual(response.data["counts"]["instructor_approved"], 1)
        self.assertEqual(response.data["completion"]["approved"], 1)
        self.assertEqual(response.data["completion"]["percent"], 20)
        self.assertEqual(response.data["completion"]["needs_attention"], 4)
        self.assertEqual(len(response.data["items"]), 5)

    def test_list_search_by_title_source_identity_fingerprint(self):
        figure = minimal_figure(identity="unique-figure")
        self.create_draft(figure, fingerprint="e" * 64, source_name="special-handout.pdf", title="Differential pair")
        client = self.client_for(self.teacher)
        for query in ("Differential", "special-handout", "unique-figure", "e" * 64):
            response = client.get(f"/api/raster/drafts/?q={query}")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(len(response.data["items"]), 1, query)
        miss = client.get("/api/raster/drafts/?q=does-not-exist")
        self.assertEqual(miss.data["items"], [])

    def test_list_filters_status_page_and_needs_attention(self):
        ids = self.make_many(4)
        first = RasterReviewDraft.objects.get(pk=ids[1])
        client = self.client_for(self.teacher)
        client.post(f"/api/raster/drafts/{first.pk}/validate/", {}, format="json")
        ready = client.get("/api/raster/drafts/?status=ready_for_review")
        self.assertEqual(ready.data["filtered"], 1)
        self.assertEqual(ready.data["items"][0]["id"], first.pk)
        page2 = client.get("/api/raster/drafts/?page=2")
        self.assertTrue(all(item["page"] == 2 for item in page2.data["items"]))
        attention = client.get("/api/raster/drafts/?needs_attention=1")
        self.assertTrue(all(item["status"] != "instructor_approved" for item in attention.data["items"]))
        all_items = client.get("/api/raster/drafts/")
        self.assertTrue(all(item["status"] != "instructor_approved" for item in all_items.data["items"]))
        # Filtered items keep overall counts for completion tracking.
        self.assertEqual(ready.data["total"], 4)

    def test_list_rejects_unknown_status_and_bad_page(self):
        client = self.client_for(self.teacher)
        self.assertEqual(client.get("/api/raster/drafts/?status=nope").status_code, 400)
        self.assertEqual(client.get("/api/raster/drafts/?page=0").status_code, 400)
        self.assertEqual(client.get("/api/raster/drafts/?page=abc").status_code, 400)

    def test_list_orders_by_page_and_figure_identity_and_supports_20_figures(self):
        ids = self.make_many(20)
        response = self.client_for(self.teacher).get("/api/raster/drafts/")
        self.assertEqual(response.data["total"], 20)
        self.assertEqual(len(response.data["items"]), 20)
        pages = [item["page"] for item in response.data["items"]]
        self.assertEqual(pages, sorted(pages))
        identities = [item["figure_identity"] for item in response.data["items"] if item["page"] == 1]
        self.assertEqual(identities, sorted(identities))
        unique_ids = {RasterReviewDraft.objects.get(pk=pk).figure_identity for pk in ids}
        self.assertEqual(len(unique_ids), 20)

    def test_list_filter_with_20_figures_isolates_by_status_and_search(self):
        self.make_many(20)
        client = self.client_for(self.teacher)
        exact = client.get("/api/raster/drafts/?q=Amplifier%2012&page=3")
        self.assertEqual(exact.data["filtered"], 1)
        self.assertEqual(exact.data["items"][0]["title"], "Amplifier 12")
        none = client.get("/api/raster/drafts/?page=9")
        self.assertEqual(none.data["filtered"], 0)
        self.assertEqual(none.data["total"], 20)

    def test_diff_original_vs_default_has_no_changes_and_keeps_remaining_issues(self):
        fig = minimal_figure(flags=True, unknowns=[
            {"kind": "missing_value", "message": "R1: value is missing.", "component": "R1"},
            {"kind": "missing_contact", "message": "R1: missing contact.", "component": "R1"},
        ])
        draft = self.draft_obj(self.create_draft(fig))
        response = self.client_for(self.teacher).get(f"/api/raster/drafts/{draft.pk}/diff/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["counts"]["added"], 0)
        self.assertEqual(response.data["counts"]["deleted"], 0)
        self.assertEqual(response.data["counts"]["changed_values"], 0)
        self.assertEqual(response.data["counts"]["resolved_uncertainties"], 0)
        self.assertEqual(response.data["counts"]["remaining_issues"], 2)

    def test_diff_reports_added_deleted_values_connections_types_and_resolved_issues(self):
        fig = minimal_figure(flags=True, unknowns=[
            {"kind": "missing_value", "message": "R1: value is missing.", "component": "R1"},
            {"kind": "missing_contact", "message": "R1: missing contact.", "component": "R1"},
            {"kind": "uncertain_orientation", "message": "R1: orientation uncertain.", "component": "R1"},
        ])
        draft = self.draft_obj(self.create_draft(fig))
        graph = solved_graph()
        # Delete R2, add R3, change R1 value and both R1 pin nets, fix confirmations.
        graph["components"] = [comp for comp in graph["components"] if comp["id"] != "R2"]
        graph["components"][1]["value"] = "2.2k"
        graph["components"][1]["pins"][0]["net"] = "sig"
        graph["components"][1]["pins"][1]["net"] = "out"
        graph["components"][1]["confirmations"] = {"orientation": True, "pin_order": True, "polarity": True}
        graph["components"][0]["confirmations"] = {"orientation": True, "pin_order": True, "polarity": True}
        graph["components"].append({
            "original_id": None, "added": True, "id": "R3", "kind": "R", "value": "10k",
            "pins": [{"label": "Terminal A", "net": "out"}, {"label": "Terminal B", "net": "0"}],
            "confirmations": {"orientation": False, "pin_order": False, "polarity": False},
        })
        saved = self.client_for(self.teacher).post(
            f"/api/raster/drafts/{draft.pk}/save/",
            {"edited_graph": graph, "base_revision": 1, "kind": "manual"},
            format="json",
        )
        self.assertEqual(saved.status_code, 200)
        diff = self.client_for(self.teacher).get(f"/api/raster/drafts/{draft.pk}/diff/")
        self.assertEqual(diff.status_code, 200)
        data = diff.data
        self.assertEqual(data["counts"]["added"], 1)
        self.assertEqual(data["added_components"][0]["id"], "R3")
        self.assertEqual(data["counts"]["deleted"], 1)
        self.assertEqual(data["deleted_components"][0]["id"], "R2")
        r1_value_change = next(item for item in data["changed_values"] if item["component"] == "R1")
        self.assertEqual(r1_value_change["to"], "2.2k")
        self.assertGreaterEqual(data["counts"]["changed_values"], 1)
        r1_pin_change = next(
            item for item in data["changed_connections"]
            if item["component"] == "R1" and item["pin"] == "Terminal A"
        )
        self.assertEqual(r1_pin_change["to"], "sig")
        self.assertGreaterEqual(data["counts"]["changed_connections"], 1)
        self.assertEqual(data["counts"]["resolved_uncertainties"], 3)
        self.assertEqual(data["counts"]["remaining_issues"], 0)

    def test_diff_against_specific_revision(self):
        draft = self.draft_obj(self.create_draft())
        client = self.client_for(self.teacher)
        first = solved_graph()
        client.post(
            f"/api/raster/drafts/{draft.pk}/save/",
            {"edited_graph": first, "base_revision": 1, "kind": "manual"},
            format="json",
        )
        second = deepcopy(first)
        second["components"][1]["value"] = "4.7k"
        client.post(
            f"/api/raster/drafts/{draft.pk}/save/",
            {"edited_graph": second, "base_revision": 2, "kind": "manual"},
            format="json",
        )
        diff = client.get(f"/api/raster/drafts/{draft.pk}/diff/?revision=2")
        self.assertEqual(diff.status_code, 200)
        self.assertEqual(diff.data["revision"], 2)
        r1_change = next(item for item in diff.data["changed_values"] if item["component"] == "R1")
        self.assertEqual(r1_change["to"], "1k")
        bad = client.get(f"/api/raster/drafts/{draft.pk}/diff/?revision=99")
        self.assertEqual(bad.status_code, 400)
        bad2 = client.get(f"/api/raster/drafts/{draft.pk}/diff/?revision=abc")
        self.assertEqual(bad2.status_code, 400)

    def test_diff_type_change_reported(self):
        fig = minimal_figure()
        draft = self.draft_obj(self.create_draft(fig))
        graph = solved_graph()
        graph["components"][2]["id"] = "C1"
        graph["components"][2]["kind"] = "C"
        graph["components"][2]["type"] = "capacitor"
        graph["components"][2]["value"] = "10u"
        graph["components"][2]["pins"] = [
            {"label": "Plate A", "net": "out"},
            {"label": "Plate B", "net": "0"},
        ]
        self.client_for(self.teacher).post(
            f"/api/raster/drafts/{draft.pk}/save/",
            {"edited_graph": graph, "base_revision": 1, "kind": "manual"},
            format="json",
        )
        diff = self.client_for(self.teacher).get(f"/api/raster/drafts/{draft.pk}/diff/")
        self.assertEqual(diff.data["changed_types"][0]["component"], "R2")
        self.assertIn("C1 (C)", diff.data["changed_types"][0]["to"])

    def test_default_graph_semantic_signature_matches_real_fixture_and_edits_change_diff(self):
        data = load_fixture("raster-3.json")
        figure = data["incomplete_figures"][0]
        graph = raster_review.default_edited_graph(figure)
        self.assertEqual(
            raster_review.graph_semantic_signature(graph),
            raster_review.graph_semantic_signature(
                raster_review.normalize_edited_graph(deepcopy(graph), figure)
            ),
        )
        graph2 = deepcopy(graph)
        r1 = next(comp for comp in graph2["components"] if comp["original_id"] == "R1")
        r1["value"] = "2.2k"
        r1["pins"][0]["net"] = "in"
        r1["pins"][1]["net"] = "out"
        r1["confirmations"]["orientation"] = True
        r1["confirmations"]["pin_order"] = True
        diff = raster_review.build_diff(figure, graph2)
        self.assertTrue(any(item["component"] == "R1" for item in diff["changed_values"]))
        self.assertGreater(len(diff["resolved_uncertainties"]), 0)

    def test_list_and_search_use_per_author_counts_only(self):
        self.make_many(4, owner=self.teacher)
        self.make_many(2, owner=self.teacher2)
        r1 = self.client_for(self.teacher).get("/api/raster/drafts/")
        r2 = self.client_for(self.teacher2).get("/api/raster/drafts/")
        self.assertEqual(r1.data["total"], 4)
        self.assertEqual(r2.data["total"], 2)
        ids1 = {item["id"] for item in r1.data["items"]}
        ids2 = {item["id"] for item in r2.data["items"]}
        self.assertFalse(ids1 & ids2)

    def test_validation_result_and_diff_remain_consistent_for_real_fixture_errors(self):
        data = load_fixture("raster-5.json")
        figure = data["incomplete_figures"][0]
        fp = hashlib.sha256(source_fixture("raster-5.pdf")).hexdigest()
        response = self.create_draft(figure, fingerprint=fp)
        draft = self.draft_obj(response)
        validated = self.client_for(self.teacher).post(
            f"/api/raster/drafts/{draft.pk}/validate/", {}, format="json"
        )
        self.assertEqual(validated.status_code, 200)
        self.assertEqual(validated.data["status"], RasterReviewDraft.STATUS_VALIDATION_REQUIRED)
        codes = {e["code"] for e in validated.data["validation"]["errors"]}
        self.assertIn("missing_value", codes)
        self.assertIn("missing_pin", codes)
        self.assertIn("ambiguous_pin", codes)
        self.assertIn("ambiguous_ground", codes)
        self.assertFalse(validated.data["draft"]["can_approve"])
        diff = self.client_for(self.teacher).get(f"/api/raster/drafts/{draft.pk}/diff/")
        self.assertGreater(diff.data["counts"]["remaining_issues"], 0)
        blocked = self.client_for(self.teacher).post(
            f"/api/raster/drafts/{draft.pk}/approve/",
            {"approve": True, "confirm_reviewed": True},
            format="json",
        )
        self.assertEqual(blocked.status_code, 409)
