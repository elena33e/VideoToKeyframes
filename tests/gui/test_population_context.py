"""Integrarea propunerilor în contextul activ al interfeței."""

import unittest
import json
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

from rdflib import RDF, URIRef

from ontology.loader import graph_sha256
from ontology_population.storage import save_review_report
from ontology_population.review import build_review_frames
from reasoning import reasoning_state

import tests.gui.test_workflow_gui as workflow_fixtures
import tests.ontology_population.test_population_sources as population_fixtures

from session_context.characteristics.graph import CTX
from session_context.graph import (
    entities_for_frame,
    snapshot_session_context,
)
from session_context.identity.graph import record_identity_decision
from session_context.identity.models import (
    IdentityDecision,
    TrackedObject,
)
from workflow.jsonld import session_to_jsonld


class PopulationContextGUITest(unittest.TestCase):
    def setUp(self):
        self.base = workflow_fixtures.WorkflowGUITest()
        self.addCleanup(self.base.doCleanups)
        self.base.setUp()
        self.base.prepare_identity_session()

        self.app = self.base.app
        self.context = self.app._get_identity_context()
        self.source = self.app.ontology_source

        self.fake = population_fixtures.PopulationSourcesTest()
        self.fake.setUp()
        self.reference_status = "consistent"
        self.candidate_status = "consistent"
        self.unsatisfiable_classes = []
        reasoner_patch = patch(
            "reasoning.service.run_reasoner", side_effect=self.fake_reasoner
        )
        self.reasoner_mock = reasoner_patch.start()
        self.addCleanup(reasoner_patch.stop)

        self.app._open_ontology()
        self.window = self.app.ontology_window
        self.addCleanup(self.cleanup_window)

    def fake_reasoner(self, source, candidate=None, *, engine, expected=None):
        status = self.reference_status if candidate is None else self.candidate_status
        return {
            "run_id": f"test-{self.reasoner_mock.call_count}",
            "engine": engine,
            "input_kind": "ontology_only" if candidate is None else "ontology_and_candidate",
            "ontology_source_sha256": source.source_sha256,
            "ontology_closure_sha256": source.closure_sha256,
            "status": status,
            "consistent": True if status == "consistent" else False if status == "inconsistent" else None,
            "unsatisfiable_classes": list(self.unsatisfiable_classes),
            "inferred_triples": [],
            "error": {"stage": "reasoning", "message": "Java indisponibil"} if status == "error" else None,
        }

    def cleanup_window(self):
        self.window.generating = False
        self.window.context_errors.clear()
        self.window.close()

    def records(self, context):
        return {
            subject
            for subject, _, _, _ in context.dataset.quads((
                None,
                RDF.type,
                CTX.CharacteristicSelectionProposal,
                None,
            ))
        }

    def confirm_identity(self, context):
        left, right = (
            entities_for_frame(context, frame_id)[0]
            for frame_id in context.frame_iris
        )
        tracked = TrackedObject(session_id=context.session_id)

        record_identity_decision(
            context,
            IdentityDecision(
                session_id=context.session_id,
                left_occurrence_iri=str(left),
                right_occurrence_iri=str(right),
                outcome="same_object",
                object_id=tracked.object_id,
                decided_by="test-user",
                justification="Confirmare manuală de test.",
            ),
            new_object=tracked,
        )

    def generate(self):
        context = self.app._current_population_context()
        self.window.generating = True

        with patch.dict(
            "gui.ontology.window.PROVIDERS",
            {
                "test": (
                    "TEST",
                    "test-model",
                    lambda **kwargs: self.fake.client,
                ),
            },
        ):
            self.window._generate(
                session_to_jsonld(self.app.session),
                str(self.source.path),
                "test",
                "test-model",
                2,
                snapshot_session_context(context),
            )

        events = []
        while not self.window.events.empty():
            event = self.window.events.get_nowait()
            if event[0] != "progress":
                events.append(event)
        self.assertEqual(2, len(events), events)
        batch, done = events
        self.assertEqual("batch", batch[0])
        self.assertEqual("done", done[0])

        self.window.events.put(batch)
        self.window.events.put(done)
        return batch[1][1]

    def poll_once(self):
        if self.window.poll_id is not None:
            self.window.after_cancel(self.window.poll_id)
            self.window.poll_id = None
        self.window._poll()

    def test_received_report_preserves_decisions_made_after_generation(self):
        observations = set(self.context.observations)
        self.generate()

        # Decizia apare după realizarea copiei pentru generare.
        self.confirm_identity(self.context)
        identities = set(self.context.identities)

        self.poll_once()
        self.poll_once()

        self.assertIs(self.context, self.app.session_context)
        self.assertEqual(2, len(self.records(self.context)))
        self.assertEqual(observations, set(self.context.observations))
        self.assertEqual(identities, set(self.context.identities))
        self.assertTrue(self.app.session_context_dirty)
        self.assertFalse(self.window.generating)
        self.assertEqual([], self.window.context_errors)
        self.assertEqual(1, self.fake.client.generate.call_count)

    def test_active_identity_context_is_used_and_marked_dirty(self):
        replacement = snapshot_session_context(self.context)
        identity = SimpleNamespace(
            context=replacement,
            dirty=False,
            winfo_exists=lambda: True,
        )
        self.app.identity_window = identity
        self.addCleanup(
            setattr, self.app, "identity_window", None
        )

        report = self.generate()
        self.poll_once()
        self.poll_once()

        self.assertIs(replacement, self.app.session_context)
        self.assertEqual(set(), self.records(self.context))
        self.assertEqual(2, len(self.records(replacement)))
        self.assertTrue(identity.dirty)
        self.assertTrue(self.app.session_context_dirty)

        # Reimportarea aceluiași raport nu creează modificări noi.
        identity.dirty = False
        self.app.session_context_dirty = False
        before = set(replacement.dataset.quads(
            (None, None, None, None)
        ))

        self.app._receive_population_report(report, self.source)

        self.assertEqual(
            before,
            set(replacement.dataset.quads(
                (None, None, None, None)
            )),
        )
        self.assertFalse(identity.dirty)
        self.assertFalse(self.app.session_context_dirty)

    def test_changed_observations_keep_results_out_of_old_context(self):
        self.generate()
        before = set(self.context.dataset.quads(
            (None, None, None, None)
        ))

        self.app.regenerate_var.set(True)
        self.base.run_description()

        self.poll_once()
        self.poll_once()

        self.assertEqual(
            before,
            set(self.context.dataset.quads(
                (None, None, None, None)
            )),
        )
        self.assertEqual(2, self.window.received)
        self.assertIsNotNone(self.window.review)
        self.assertEqual(1, len(self.window.context_errors))
        self.assertIn(
            "Contextul nu a fost actualizat",
            self.window.status.get(),
        )

    def test_start_copies_current_context_and_blocks_main_close(self):
        replacement = snapshot_session_context(self.context)
        self.confirm_identity(replacement)
        self.app.session_context = replacement

        with patch("gui.ontology.window.Thread") as thread:
            self.window._start()

        copied = thread.call_args.kwargs["args"][-1]
        self.assertIsNot(copied, replacement)
        self.assertEqual(
            set(replacement.identities),
            set(copied.identities),
        )

        with (
            patch.object(self.base.root, "destroy") as destroy,
            patch("gui.workflow_app.messagebox.showinfo") as info,
        ):
            self.app._close()

        destroy.assert_not_called()
        info.assert_called_once()

    def test_popup_close_waits_for_received_reports(self):
        self.generate()
        self.window.close()

        self.assertTrue(self.window.winfo_exists())

        self.poll_once()
        self.poll_once()
        self.window.close()

        self.assertEqual(2, len(self.records(self.context)))
        self.assertTrue(self.app.session_context_dirty)
        self.assertFalse(self.window.winfo_exists())

    def test_reasoning_runs_before_review_and_reuses_reference(self):
        report = self.generate()
        self.assertEqual(3, self.reasoner_mock.call_count)
        checks = [item["reasoning"] for item in report["graphs"].values()]
        self.assertEqual(["consistent", "consistent"], [item["status"] for item in checks])
        self.assertIs(checks[0]["reference"], checks[1]["reference"])
        self.poll_once()
        self.assertIn("consistent", self.window.review.logic_status.cget("text"))

    def test_inconsistent_candidate_is_visible_and_remains_a_proposal(self):
        self.candidate_status = "inconsistent"
        self.unsatisfiable_classes = ["https://example.test/population#Item"]
        report = self.generate()
        self.assertTrue(all(
            item["reasoning"]["status"] == "inconsistent"
            for item in report["graphs"].values()
        ))
        self.poll_once()
        self.assertIn("inconsistent", self.window.review.logic_status.cget("text"))
        self.assertEqual(2, len(self.records(self.context)))

    def test_reference_error_is_not_a_logical_inconsistency(self):
        self.reference_status = "error"
        report = self.generate()
        self.assertEqual(1, self.reasoner_mock.call_count)
        for item in report["graphs"].values():
            self.assertEqual("error", item["reasoning"]["status"])
            self.assertIsNone(item["reasoning"]["candidate"])
        self.poll_once()
        self.assertIn("eroare tehnică", self.window.review.logic_status.cget("text"))

    def test_inconsistent_reference_does_not_blame_candidate(self):
        self.reference_status = "inconsistent"
        report = self.generate()
        self.assertEqual(1, self.reasoner_mock.call_count)
        self.assertTrue(all(
            item["reasoning"]["status"] == "reference_inconsistent"
            for item in report["graphs"].values()
        ))
        self.poll_once()
        self.assertIn("Ontologia de bază", self.window.review.logic_status.cget("text"))

    def test_edit_marks_check_stale_and_save_preserves_that_state(self):
        self.generate()
        self.poll_once()
        review = self.window.review
        frame = review.frames[0]
        graph = review.revisions[frame.analysis_id].graph
        graph.add((URIRef("urn:test:edit"), RDF.type, URIRef("urn:test:Extra")))
        review._show_individual()
        self.assertIn("reverificarea", review.logic_status.cget("text"))
        saved = self.base.folder / "reasoning-review.json"
        save_review_report(saved, review.frames, review.revisions)
        data = json.loads(saved.read_text(encoding="utf-8"))
        self.assertEqual("stale", data["graphs"][frame.analysis_id]["reasoning"]["state_at_save"])

    def test_edit_during_recheck_does_not_make_result_current(self):
        self.generate()
        self.poll_once()
        review = self.window.review
        frame = review.frames[0]
        graph = review.revisions[frame.analysis_id].graph
        with patch("gui.ontology.review.Thread") as thread:
            review._recheck_reasoning()
        snapshot_args = thread.call_args.kwargs["args"]
        graph.add((URIRef("urn:test:late-edit"), RDF.type, URIRef("urn:test:Extra")))
        review._check_worker(*snapshot_args)
        review.after_cancel(review.reasoning_poll_id)
        review.reasoning_poll_id = None
        review._poll_reasoning()
        self.assertEqual("stale", reasoning_state(review.frames[0].reasoning, graph))
        self.assertIn("reverificarea", review.logic_status.cget("text"))

    def test_recheck_uses_edited_graph(self):
        self.generate()
        self.poll_once()
        review = self.window.review
        graph = review.revisions[review.frames[0].analysis_id].graph
        graph.add((URIRef("urn:test:edit"), RDF.type, URIRef("urn:test:Extra")))
        with patch("gui.ontology.review.Thread") as thread:
            review._recheck_reasoning()
        review._check_worker(*thread.call_args.kwargs["args"])
        review.after_cancel(review.reasoning_poll_id)
        review.reasoning_poll_id = None
        review._poll_reasoning()
        self.assertEqual(graph_sha256(graph), review.frames[0].reasoning["candidate_sha256"])
        self.assertEqual("consistent", reasoning_state(review.frames[0].reasoning, graph))

    def test_ontology_change_is_preserved_as_stale_when_saving(self):
        self.generate()
        self.poll_once()
        review = self.window.review
        changed = replace(review.ontology_source, closure_sha256="0" * 64)
        saved = self.base.folder / "changed-ontology-review.json"
        save_review_report(
            saved, review.frames, review.revisions, ontology_source=changed
        )
        data = json.loads(saved.read_text(encoding="utf-8"))
        self.assertTrue(all(
            item["reasoning"]["state_at_save"] == "stale"
            for item in data["graphs"].values()
        ))

    def test_saved_checks_can_be_reloaded(self):
        self.generate()
        self.poll_once()
        review = self.window.review
        saved = self.base.folder / "checked-review.json"
        save_review_report(saved, review.frames, review.revisions)
        frames = build_review_frames(
            session_to_jsonld(self.app.session),
            json.loads(saved.read_text(encoding="utf-8")),
        )
        self.assertTrue(all(
            reasoning_state(frame.reasoning, frame.graph) == "consistent"
            for frame in frames
        ))

    def test_recheck_result_stays_with_its_frame_after_navigation(self):
        self.generate()
        self.poll_once()
        review = self.window.review
        second_check = review.frames[1].reasoning
        with patch("gui.ontology.review.Thread") as thread:
            review._recheck_reasoning()
        review.selector.current(1)
        review._show_frame()
        review._check_worker(*thread.call_args.kwargs["args"])
        review.after_cancel(review.reasoning_poll_id)
        review.reasoning_poll_id = None
        review._poll_reasoning()
        self.assertIs(second_check, review.frames[1].reasoning)
        self.assertEqual(1, review.selector.current())

if __name__ == "__main__":
    unittest.main()
