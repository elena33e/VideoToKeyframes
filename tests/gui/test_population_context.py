"""Integrarea propunerilor și livrarea progresivă a verificărilor logice.

Generarea și reasonerul sunt simulate; evenimentele sunt consumate explicit,
fără apeluri API sau rulări Java în aceste teste.
"""

import unittest
import json
from queue import Empty
from dataclasses import replace
from unittest.mock import patch

from rdflib import RDF, URIRef

from ontology.loader import graph_sha256
from ontology_population.storage import save_review_report
from ontology_population.review import build_review_frames
from reasoning import reasoning_state
from reasoning.cache import ReasoningCache

import tests.gui.test_workflow_gui as workflow_fixtures
import tests.ontology_population.test_population_sources as population_fixtures

from session_context.persistence import CTX
from session_context.graph import (
    entities_for_frame,
    snapshot_session_context,
)
from session_context.identity.graph import (
    active_decisions,
    object_for_occurrence,
    record_identity_decision,
)
from session_context.identity.models import (
    IdentityDecision,
    TrackedObject,
)
from session_context.identity.resolution.retraction import (
    prepare_occurrence_retraction,
)
from session_context.persistence import load_session_context
from workflow.jsonld import session_to_jsonld
from copy import deepcopy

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

        # Fiecare test numără rulările pornind de la un cache gol.
        self.app.reasoning_cache = ReasoningCache()
        self.app._open_ontology()
        self.window = self.app.ontology_window
        self.addCleanup(self.cleanup_window)

    def fake_reasoner(
            self,
            source,
            candidate=None,
            *,
            engine,
            expected=None,
            candidate_sha256=None,
            consistency_only=False,
    ):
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
        if not self.window.winfo_exists():
            return
        if self.window.review is not None:
            self.window.review.finish_automatic_checks()
            # Firele pentru verificările manuale sunt simulate în teste.
            self.window.review.checking_analysis_id = None
        self.window.checking_ontology = False
        self.window.generating = False
        self.window.context_errors.clear()
        self.window.close()

    def disable_autosave(self):
        autosave = patch.object(self.app, "_autosave_identity_context")
        autosave.start()
        self.addCleanup(autosave.stop)

    def records(self, context):
        return {
            subject
            for subject, _, _, _ in context.dataset.quads((
                None,
                RDF.type,
                CTX.PopulationRecord,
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
        """Produce evenimentele fără a le aplica interfeței."""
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
                analysis_ids=self.window.frame_choices.chosen(),
            )

        events = []
        while True:
            try:
                event = self.window.events.get_nowait()
            except Empty:
                break
            if event[0] != "progress":
                events.append(event)

        batches = [event for event in events if event[0] == "batch"]
        self.assertEqual(
            1, len(batches),
            "Generarea trebuie să publice un batch înainte de verificări. "
            f"Evenimente primite: {events}",
        )
        self.assertEqual("batch", events[0][0])
        self.assertEqual("done", events[-1][0])
        self.generated_events = tuple(events)

        for event in events:
            self.window.events.put(event)

        # Raportul publicat rămâne independent de rezultatele reasoningului.
        return batches[0][1][1]

    def poll_once(self):
        """Aplică exact un eveniment, fără pornirea buclei Tk."""
        if self.window.poll_id is not None:
            self.window.after_cancel(self.window.poll_id)
            self.window.poll_id = None
        self.window._poll()

    def finish_generation(self):
        while not self.window.events.empty():
            self.poll_once()
        self.assertFalse(self.window.generating)
        if self.window.review is not None:
            self.assertFalse(self.window.review.automatic_pending)
            self.assertIsNone(self.window.review.automatic_active_id)

    def checked_review(self):
        self.generate()
        self.finish_generation()
        self.assertIsNotNone(self.window.review)
        return self.window.review

    def start_recheck(self, *, force=False):
        review = self.window.review
        with patch("gui.ontology.review.Thread") as thread:
            review._recheck_reasoning(force=force)
        thread.assert_called_once()
        return thread.call_args.kwargs["args"]

    def finish_recheck(self, args):
        review = self.window.review
        review._check_worker(*args)
        if review.reasoning_poll_id is not None:
            review.after_cancel(review.reasoning_poll_id)
            review.reasoning_poll_id = None
        review._poll_reasoning()


    def start_ontology_check(self, *, force=False):
        # Testăm separat componenta independentă, ascunsă în fluxul principal.
        self.window.tabs.add(self.window.ontology_tab)
        with patch("gui.ontology.window.Thread") as thread:
            self.window._start_ontology_check(force=force)

        thread.assert_called_once()
        return thread.call_args.kwargs["args"]

    def finish_ontology_check(self, args):
        self.window._check_ontology(*args)
        self.poll_once()
        self.assertFalse(self.window.checking_ontology)

    def test_received_report_preserves_decisions_made_after_generation(self):
        self.disable_autosave()
        observations = set(self.context.observations)
        self.generate()

        # Decizia apare după realizarea copiei pentru generare.
        self.confirm_identity(self.context)
        identities = set(self.context.identities)

        self.finish_generation()

        self.assertIs(self.context, self.app.session_context)
        self.assertEqual(2, len(self.records(self.context)))
        self.assertEqual(observations, set(self.context.observations))
        self.assertEqual(identities, set(self.context.identities))
        self.assertTrue(self.app.session_context_dirty)
        self.assertFalse(self.window.generating)
        self.assertEqual([], self.window.context_errors)
        self.assertEqual(1, self.fake.client.generate.call_count)


    def test_received_report_is_saved_and_restorable(self):
        self.generate()
        self.finish_generation()

        store = self.app._session_store()

        self.assertIsNotNone(store)

        destination = store.path_for(
            self.context.session_id,
            self.context.source_sha256,
        )

        self.assertIsNotNone(destination)
        self.assertTrue(destination.is_file())
        self.assertFalse(self.app.session_context_dirty)

        restored = load_session_context(
            destination,
            expected_session_id=self.context.session_id,
            expected_source_sha256=self.context.source_sha256,
        )

        self.assertEqual(2, len(self.records(restored)))

    def prepared_retraction(self):
        """Confirmă perechea din sesiune și pregătește scoaterea primeia."""
        self.confirm_identity(self.context)
        frame_id = next(iter(self.context.frame_iris))
        occurrence = entities_for_frame(self.context, frame_id)[0]
        prepared = prepare_occurrence_retraction(
            self.context,
            occurrence,
            decided_by="test-user",
            justification="Retragere de test.",
        )
        return occurrence, prepared

    def test_occurrence_retraction_is_applied_and_saved(self):
        occurrence, prepared = self.prepared_retraction()
        self.assertIsNotNone(object_for_occurrence(self.context, occurrence))

        self.app._receive_occurrence_retraction(prepared)

        self.assertIs(self.context, self.app.session_context)
        self.assertIsNone(object_for_occurrence(self.context, occurrence))
        self.assertFalse(self.app.session_context_dirty)

        destination = self.app._session_store().path_for(
            self.context.session_id,
            self.context.source_sha256,
        )
        restored = load_session_context(destination)
        self.assertEqual(
            set(self.context.identities), set(restored.identities)
        )

    def test_occurrence_retraction_is_refused_for_changed_observations(self):
        _, prepared = self.prepared_retraction()
        before = set(self.context.identities)

        with patch(
            "gui.workflow_app.context_source_sha256", return_value="f" * 64
        ):
            with self.assertRaisesRegex(ValueError, "Observațiile s-au schimbat"):
                self.app._receive_occurrence_retraction(prepared)

        self.assertEqual(before, set(self.context.identities))

    def select_source_individual(self, review):
        """Dă un tip individului e1 din cadrul curent și îl selectează."""
        frame = review.frames[review.selector.current()]
        revision = review._current_revision()
        individual = URIRef(frame.entity_iris_by_source_id["e1"])
        class_iri = URIRef("https://example.test/eggs#Ou")
        self.assertTrue(revision.add_type(individual, class_iri))
        review._render_tree((individual, class_iri))
        occurrence = frame.occurrence_for_individual(
            individual, revision.graph
        )
        return individual, class_iri, occurrence

    def test_cancelled_separation_is_saved_and_allows_the_group(self):
        review = self.checked_review()
        occurrences = []
        for frame_id in self.context.frame_iris:
            occurrences.append(entities_for_frame(self.context, frame_id)[0])
        record_identity_decision(
            self.context,
            IdentityDecision(
                session_id=self.context.session_id,
                left_occurrence_iri=str(occurrences[0]),
                right_occurrence_iri=str(occurrences[1]),
                outcome="different_objects",
                decided_by="test-user",
                justification="Separare greșită de test.",
            ),
        )
        with self.assertRaisesRegex(ValueError, "separat anterior"):
            self.confirm_identity(self.context)

        _, _, occurrence = self.select_source_individual(review)
        self.assertIn(occurrence, occurrences)
        self.assertEqual(
            "normal", str(review.cancel_separation_button.cget("state")),
        )

        with patch(
            "gui.ontology.window.ask_target_group", return_value="0",
        ) as ask, patch(
            "gui.ontology.window.simpledialog.askstring",
            side_effect=["test-user", "Este același ou"],
        ), patch(
            "gui.ontology.window.messagebox.askyesno", return_value=True,
        ) as summary:
            review._cancel_selected_separation()

        self.assertEqual(1, len(ask.call_args.args[3]))
        self.assertIn("Separări anulate: 1", summary.call_args.args[1])
        self.assertEqual(
            [], active_decisions(self.context, "different_objects"),
        )
        self.assertFalse(self.app.session_context_dirty)

        destination = self.app._session_store().path_for(
            self.context.session_id,
            self.context.source_sha256,
        )
        restored = load_session_context(destination)
        self.assertEqual(
            set(self.context.identities), set(restored.identities)
        )

        # Aceleași apariții pot fi acum confirmate împreună.
        self.confirm_identity(self.context)
        self.assertIsNotNone(object_for_occurrence(self.context, occurrence))

    def test_the_review_opens_at_the_requested_individual(self):
        review = self.checked_review()
        last = len(review.frames) - 1
        self.assertGreater(last, 0)
        review.selector.current(last)
        individual, _, _ = self.select_source_individual(review)
        frame_id = review.frames[last].frame_id
        review.selector.current(0)
        review._show_frame()
        self.assertIsNone(review._selected_individual())

        self.assertTrue(review.select_individual(frame_id, individual))

        self.assertEqual(last, review.selector.current())
        self.assertEqual(individual, review._selected_individual())
        self.assertEqual(
            "normal", str(review.leave_group_button.cget("state")),
        )

        # Fără individ în graf, cadrul afișat nu se schimbă.
        missing = URIRef("urn:test:missing")
        first_id = review.frames[0].frame_id
        self.assertFalse(review.select_individual(first_id, missing))
        self.assertFalse(review.select_individual("necunoscut", individual))
        self.assertEqual(last, review.selector.current())

    def test_leaving_with_separation_is_saved_and_blocks_the_group(self):
        review = self.checked_review()
        self.confirm_identity(self.context)
        _, _, occurrence = self.select_source_individual(review)

        with patch(
            "gui.ontology.window.simpledialog.askstring",
            side_effect=["test-user", "Este alt ou"],
        ), patch(
            "gui.ontology.window.messagebox.askyesnocancel",
            return_value=True,
        ):
            review._leave_selected_group()

        self.assertIsNone(object_for_occurrence(self.context, occurrence))
        self.assertEqual(
            1, len(active_decisions(self.context, "different_objects")),
        )
        with self.assertRaisesRegex(ValueError, "separat anterior"):
            self.confirm_identity(self.context)

        destination = self.app._session_store().path_for(
            self.context.session_id,
            self.context.source_sha256,
        )
        restored = load_session_context(destination)
        self.assertEqual(
            set(self.context.identities), set(restored.identities)
        )

    def test_deleting_a_confirmed_individual_leaves_the_group_first(self):
        review = self.checked_review()
        self.confirm_identity(self.context)
        revision = review._current_revision()
        individual, class_iri, occurrence = self.select_source_individual(
            review
        )
        self.assertIsNotNone(object_for_occurrence(self.context, occurrence))
        self.assertEqual("normal", str(review.leave_group_button.cget("state")))

        with patch(
            "gui.ontology.window.simpledialog.askstring",
            side_effect=["test-user", "Individ greșit"],
        ), patch(
            "gui.ontology.window.messagebox.askyesno", return_value=True,
        ) as summary:
            review._remove_selected_individual()

        self.assertIn("se desface", summary.call_args.args[1])
        self.assertIsNone(object_for_occurrence(self.context, occurrence))
        self.assertNotIn((individual, RDF.type, class_iri), revision.graph)

        destination = self.app._session_store().path_for(
            self.context.session_id,
            self.context.source_sha256,
        )
        restored = load_session_context(destination)
        self.assertEqual(
            set(self.context.identities), set(restored.identities)
        )

        # Anularea readuce individul, dar nu și grupul confirmat.
        review._undo_edit()
        self.assertIn((individual, RDF.type, class_iri), revision.graph)
        self.assertIsNone(object_for_occurrence(self.context, occurrence))

    def test_changed_observations_keep_results_out_of_old_context(self):
        self.generate()
        before = set(self.context.dataset.quads(
            (None, None, None, None)
        ))

        # Interfața blochează descrierea cât este deschisă fereastra.
        # Aici ocolim blocarea, ca să verificăm și protecția contextului.
        self.app.regenerate_var.set(True)
        with patch.object(self.app, "ontology_window", None):
            self.base.run_description()

        self.finish_generation()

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
        self.disable_autosave()
        self.generate()
        self.window.close()

        self.assertTrue(self.window.winfo_exists())

        self.finish_generation()
        self.window.close()

        self.assertEqual(2, len(self.records(self.context)))
        self.assertTrue(self.app.session_context_dirty)
        self.assertFalse(self.window.winfo_exists())

    def test_graphs_are_published_before_reasoning_and_updated_afterwards(self):
        original_run = self.fake_reasoner

        def observe(
            source,
            candidate=None,
            *,
            engine,
            expected=None,
            candidate_sha256=None,
            consistency_only=False,
        ):
            with self.window.events.mutex:
                kinds = [
                    event[0]
                    for event in self.window.events.queue
                ]

            self.assertTrue(kinds)
            self.assertEqual("batch", kinds[0])

            return original_run(
                source,
                candidate,
                engine=engine,
                expected=expected,
                candidate_sha256=candidate_sha256,
            )

        self.reasoner_mock.side_effect = observe
        report = self.generate()
        self.poll_once()

        review = self.window.review
        self.assertIsNotNone(review)
        self.assertEqual(2, len(review.frames))
        self.assertTrue(all(frame.reasoning is None for frame in review.frames))
        self.assertTrue(review.reasoning_busy)
        self.assertIn("așteptarea", review.logic_status.cget("text"))

        self.finish_generation()
        checks = [frame.reasoning for frame in review.frames]
        self.assertEqual(3, self.reasoner_mock.call_count)
        self.assertEqual(
            ["consistent", "consistent"],
            [check["status"] for check in checks],
        )
        self.assertIs(checks[0]["reference"], checks[1]["reference"])
        self.assertFalse(review.reasoning_busy)
        self.assertTrue(all(
            candidate.get("reasoning") is None
            for candidate in report["graphs"].values()
        ))

    def test_automatic_results_are_applied_one_graph_at_a_time(self):
        self.generate()
        self.poll_once()  # batch
        review = self.window.review
        first_id, second_id = (frame.analysis_id for frame in review.frames)

        self.poll_once()  # primul reasoning_started
        self.assertEqual(first_id, review.automatic_active_id)
        self.assertIn("Se verifică", review.logic_status.cget("text"))

        self.poll_once()  # primul reasoning_result
        self.assertEqual("consistent", review.frames[0].reasoning["status"])
        self.assertIsNone(review.frames[1].reasoning)
        self.assertEqual({second_id}, review.automatic_pending)
        self.assertIsNone(review.automatic_active_id)
        self.assertTrue(review.reasoning_busy)
        self.finish_generation()

    def test_manual_check_waits_for_automatic_checks(self):
        self.generate()
        self.poll_once()
        review = self.window.review

        self.assertEqual("disabled", str(review.recheck_button["state"]))
        self.assertEqual("disabled", str(review.force_check_button["state"]))
        with patch("gui.ontology.review.Thread") as thread:
            review._recheck_reasoning(force=True)
        thread.assert_not_called()

        self.finish_generation()
        self.assertEqual("normal", str(review.recheck_button["state"]))
        self.assertEqual("normal", str(review.force_check_button["state"]))

    def test_inconsistent_candidate_is_visible_and_remains_a_proposal(self):
        self.candidate_status = "inconsistent"
        self.unsatisfiable_classes = ["https://example.test/population#Item"]
        review = self.checked_review()
        self.assertTrue(all(
            frame.reasoning["status"] == "inconsistent"
            for frame in review.frames
        ))
        self.assertIn("inconsistent", review.logic_status.cget("text"))
        self.assertEqual(2, len(self.records(self.context)))

    def test_reference_error_is_not_a_logical_inconsistency(self):
        self.reference_status = "error"
        review = self.checked_review()
        self.assertEqual(
            len(review.frames),
            self.reasoner_mock.call_count,
        )
        for frame in review.frames:
            self.assertEqual("error", frame.reasoning["status"])
            self.assertIsNone(frame.reasoning["candidate"])
        self.assertIn("eroare tehnică", review.logic_status.cget("text"))

    def test_inconsistent_reference_does_not_blame_candidate(self):
        self.reference_status = "inconsistent"
        review = self.checked_review()
        self.assertEqual(1, self.reasoner_mock.call_count)
        self.assertTrue(all(
            frame.reasoning["status"] == "reference_inconsistent"
            for frame in review.frames
        ))
        self.assertIn("Ontologia de bază", review.logic_status.cget("text"))

    def test_edit_marks_check_stale_and_save_preserves_that_state(self):
        review = self.checked_review()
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
        review = self.checked_review()
        frame = review.frames[0]
        graph = review.revisions[frame.analysis_id].graph
        snapshot_args = self.start_recheck()
        graph.add((URIRef("urn:test:late-edit"), RDF.type, URIRef("urn:test:Extra")))
        self.finish_recheck(snapshot_args)
        self.assertEqual("stale", reasoning_state(review.frames[0].reasoning, graph))
        self.assertIn("reverificarea", review.logic_status.cget("text"))

    def test_recheck_uses_edited_graph(self):
        review = self.checked_review()
        graph = review.revisions[review.frames[0].analysis_id].graph
        graph.add((URIRef("urn:test:edit"), RDF.type, URIRef("urn:test:Extra")))
        self.finish_recheck(self.start_recheck())
        self.assertEqual(graph_sha256(graph), review.frames[0].reasoning["candidate_sha256"])
        self.assertEqual("consistent", reasoning_state(review.frames[0].reasoning, graph))

    def test_ontology_change_is_preserved_as_stale_when_saving(self):
        review = self.checked_review()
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
        review = self.checked_review()
        reference = {
            **review.frames[0].reasoning["reference"],
            "unsatisfiable_classes": ["urn:test:Impossible"],
            "inferred_triples": [{
                "subject": "<urn:test:Entity>",
                "predicate": RDF.type.n3(),
                "object": "<urn:test:InferredType>",
            }],
        }

        # Copii distincte, dar cu același conținut.
        frames = [
            replace(
                frame,
                reasoning={
                    **frame.reasoning,
                    "reference": deepcopy(reference),
                },
            )
            for frame in review.frames
        ]
        before = deepcopy([frame.reasoning for frame in frames])

        saved = self.base.folder / "checked-review.json"
        save_review_report(saved, frames, review.revisions)
        data = json.loads(saved.read_text(encoding="utf-8"))

        self.assertEqual(2, data["review_version"])
        self.assertEqual(1, len(data["reasoning_references"]))

        for item in data["graphs"].values():
            self.assertNotIn("reference", item["reasoning"])
            self.assertIn(
                item["reasoning"]["reference_id"],
                data["reasoning_references"],
            )

        self.assertEqual(
            before, [frame.reasoning for frame in frames]
        )

        saved_document = deepcopy(data)
        restored = build_review_frames(
            session_to_jsonld(self.app.session), data
        )

        self.assertEqual(saved_document, data)
        self.assertEqual(len(frames), len(restored))

        for expected, frame in zip(before, restored):
            self.assertEqual(
                {**expected, "state_at_save": "consistent"},
                frame.reasoning,
            )
            self.assertEqual(
                "consistent",
                reasoning_state(frame.reasoning, frame.graph),
            )

        self.assertIs(
            restored[0].reasoning["reference"],
            restored[1].reasoning["reference"],
        )

    def test_recheck_result_stays_with_its_frame_after_navigation(self):
        review = self.checked_review()
        second_check = review.frames[1].reasoning
        args = self.start_recheck()
        review.selector.current(1)
        review._show_frame()
        self.finish_recheck(args)
        self.assertIs(second_check, review.frames[1].reasoning)
        self.assertEqual(1, review.selector.current())


    def test_recheck_reuses_result_and_force_executes_again(self):
        review = self.checked_review()
        calls_before = self.reasoner_mock.call_count
        self.finish_recheck(self.start_recheck())

        self.assertEqual(calls_before, self.reasoner_mock.call_count)
        self.assertTrue(review.frames[0].reasoning["reused"])

        self.finish_recheck(self.start_recheck(force=True))

        self.assertEqual(calls_before + 2, self.reasoner_mock.call_count)
        self.assertFalse(review.frames[0].reasoning["reused"])

    def test_edit_before_automatic_result_remains_stale(self):
        self.generate()
        self.poll_once()
        review = self.window.review
        frame = review.frames[0]
        graph = review.revisions[frame.analysis_id].graph
        graph.add((
            URIRef("urn:test:edited-before-result"),
            RDF.type,
            URIRef("urn:test:Extra"),
        ))

        self.finish_generation()
        self.assertEqual(
            "stale", reasoning_state(review.frames[0].reasoning, graph)
        )

    def test_unexpected_reasoning_error_keeps_generated_graphs(self):
        with patch.object(
            self.window.reasoning_cache,
            "verify",
            side_effect=RuntimeError("Eroare de verificare simulată."),
        ) as verify:
            self.generate()

        self.finish_generation()
        review = self.window.review
        self.assertEqual(2, len(review.frames))
        self.assertEqual(2, verify.call_count)
        self.assertTrue(all(frame.reasoning is None for frame in review.frames))
        self.assertEqual(
            {frame.analysis_id for frame in review.frames},
            set(review.reasoning_errors),
        )
        self.assertIn("eșuat tehnic", review.logic_status.cget("text"))
        self.assertIn("Procesare încheiată", self.window.status.get())

    def test_stop_leaves_unchecked_graphs_available(self):
        original_verify = self.window.reasoning_cache.verify

        def verify_then_stop(*args, **kwargs):
            check = original_verify(*args, **kwargs)
            self.window.stop.set()
            return check

        with patch.object(
            self.window.reasoning_cache,
            "verify",
            side_effect=verify_then_stop,
        ):
            self.generate()

        self.finish_generation()
        review = self.window.review
        self.assertEqual(2, len(review.frames))
        self.assertIsNotNone(review.frames[0].reasoning)
        self.assertIsNone(review.frames[1].reasoning)
        self.assertFalse(review.reasoning_busy)

    def test_main_close_waits_for_manual_reasoning_after_generation(self):
        self.checked_review()
        self.assertFalse(self.window.generating)
        args = self.start_recheck()
        self.assertTrue(self.window.busy)

        with (
            patch.object(self.base.root, "destroy") as destroy,
            patch("gui.workflow_app.messagebox.showinfo") as info,
        ):
            self.app._close()

        destroy.assert_not_called()
        info.assert_called_once()
        self.finish_recheck(args)
        self.assertFalse(self.window.busy)


    def test_distinct_reference_results_are_preserved(self):
        review = self.checked_review()
        second = review.frames[1]
        variants = (
            ("rerun", {"run_id": "another-reference-run"}),
            (
                "environment",
                {"environment": {"java_version": "other"}},
            ),
        )

        for name, changes in variants:
            with self.subTest(name=name):
                reference = {
                    **second.reasoning["reference"],
                    **changes,
                }
                frames = list(review.frames)
                frames[1] = replace(
                    second,
                    reasoning={
                        **second.reasoning,
                        "reference": reference,
                    },
                )

                saved = self.base.folder / f"references-{name}.json"
                save_review_report(saved, frames, review.revisions)
                data = json.loads(saved.read_text(encoding="utf-8"))

                self.assertEqual(
                    2, len(data["reasoning_references"])
                )

                restored = build_review_frames(
                    session_to_jsonld(self.app.session), data
                )

                for expected, frame in zip(frames, restored):
                    self.assertEqual(
                        expected.reasoning["reference"],
                        frame.reasoning["reference"],
                    )

    def test_version_one_reasoning_report_still_loads(self):
        review = self.checked_review()
        saved = self.base.folder / "legacy-reasoning.json"
        save_review_report(saved, review.frames, review.revisions)

        legacy = json.loads(saved.read_text(encoding="utf-8"))
        references = legacy.pop("reasoning_references")
        legacy["review_version"] = 1

        for item in legacy["graphs"].values():
            check = item["reasoning"]
            reference_id = check.pop("reference_id")
            check["reference"] = deepcopy(references[reference_id])

        before = deepcopy(legacy)
        restored = build_review_frames(
            session_to_jsonld(self.app.session), legacy
        )

        self.assertEqual(before, legacy)

        for frame in restored:
            self.assertEqual(
                legacy["graphs"][frame.analysis_id]["reasoning"],
                frame.reasoning,
            )
            self.assertEqual(
                "consistent",
                reasoning_state(frame.reasoning, frame.graph),
            )

    def test_missing_reasoning_reference_is_rejected(self):
        review = self.checked_review()
        saved = self.base.folder / "missing-reference.json"
        save_review_report(saved, review.frames, review.revisions)

        data = json.loads(saved.read_text(encoding="utf-8"))
        data["reasoning_references"].clear()

        with self.assertRaisesRegex(
            ValueError, "Referință de reasoning"
        ):
            build_review_frames(
                session_to_jsonld(self.app.session), data
            )

    def test_ontology_check_is_reused_by_population(self):
        cache = self.window.reasoning_cache

        first = cache.verify_ontology(self.source)
        second = cache.verify_ontology(self.source)

        self.assertEqual("ontology_only", first["input_kind"])
        self.assertEqual("consistent", first["status"])
        self.assertFalse(first["reused"])
        self.assertTrue(second["reused"])
        self.assertEqual(first["run_id"], second["run_id"])
        self.assertEqual(1, self.reasoner_mock.call_count)

        self.generate()
        self.finish_generation()

        # O referință comună și cele două mini-grafuri.
        self.assertEqual(3, self.reasoner_mock.call_count)

        for frame in self.window.review.frames:
            self.assertEqual(
                first["run_id"],
                frame.reasoning["reference"]["run_id"],
            )

    def test_forced_ontology_check_invalidates_related_candidate_cache(self):
        review = self.checked_review()
        cache = self.window.reasoning_cache
        calls_before = self.reasoner_mock.call_count

        reference = cache.verify_ontology(
            review.ontology_source,
            force=True,
        )
        self.assertFalse(reference["reused"])

        for frame in review.frames:
            check = cache.verify(
                review.ontology_source,
                frame.graph,
            )
            self.assertFalse(check["reused"])
            self.assertEqual(
                reference["run_id"],
                check["reference"]["run_id"],
            )

        self.assertEqual(
            calls_before + 1 + len(review.frames),
            self.reasoner_mock.call_count,
        )

    def test_ontology_technical_errors_are_retried(self):
        self.reference_status = "error"
        cache = self.window.reasoning_cache

        first = cache.verify_ontology(self.source)
        second = cache.verify_ontology(self.source)

        self.assertEqual("error", first["status"])
        self.assertEqual("error", second["status"])
        self.assertIsNone(first["consistent"])
        self.assertFalse(first["reused"])
        self.assertFalse(second["reused"])
        self.assertEqual(2, self.reasoner_mock.call_count)

    def test_inconsistent_ontology_result_is_cached(self):
        self.reference_status = "inconsistent"
        cache = self.window.reasoning_cache

        first = cache.verify_ontology(self.source)
        second = cache.verify_ontology(self.source)

        self.assertEqual("inconsistent", first["status"])
        self.assertFalse(first["consistent"])
        self.assertTrue(second["reused"])
        self.assertEqual(1, self.reasoner_mock.call_count)


    def test_forced_candidate_check_invalidates_related_candidate_cache(self):
        review = self.checked_review()
        cache = self.window.reasoning_cache
        source = review.ontology_source
        first, second = review.frames
        calls_before = self.reasoner_mock.call_count

        forced = cache.verify(source, first.graph, force=True)

        self.assertFalse(forced["reused"])
        self.assertEqual(
            calls_before + 2,
            self.reasoner_mock.call_count,
        )

        other = cache.verify(source, second.graph)

        self.assertFalse(other["reused"])
        self.assertIs(
            forced["reference"],
            other["reference"],
        )
        self.assertEqual(
            calls_before + 3,
            self.reasoner_mock.call_count,
        )

        again = cache.verify(source, first.graph)

        self.assertTrue(again["reused"])
        self.assertEqual(
            calls_before + 3,
            self.reasoner_mock.call_count,
        )

    def test_forced_reference_error_does_not_restore_old_candidate_results(self):
        review = self.checked_review()
        cache = self.window.reasoning_cache
        source = review.ontology_source
        first, second = review.frames
        calls_before = self.reasoner_mock.call_count
        self.reference_status = "error"

        forced = cache.verify(source, first.graph, force=True)
        other = cache.verify(source, second.graph)

        for check in (forced, other):
            self.assertEqual("error", check["status"])
            self.assertFalse(check["reused"])
            self.assertIsNone(check["candidate"])

        # Referința cu eroare este reîncercată.
        # Candidații nu sunt rulați.
        self.assertEqual(
            calls_before + 2,
            self.reasoner_mock.call_count,
        )

    def test_forcing_one_engine_keeps_other_engine_cache(self):
        review = self.checked_review()
        cache = self.window.reasoning_cache
        source = review.ontology_source
        graph = review.frames[0].graph

        pellet = cache.verify(
            source,
            graph,
            engine="pellet",
        )

        cache.verify(
            source,
            graph,
            engine="hermit",
            force=True,
        )

        calls_before = self.reasoner_mock.call_count
        reused = cache.verify(
            source,
            graph,
            engine="pellet",
        )

        self.assertTrue(reused["reused"])
        self.assertIs(
            pellet["reference"],
            reused["reference"],
        )
        self.assertEqual(
            calls_before,
            self.reasoner_mock.call_count,
        )

    def test_ontology_check_does_not_require_session_or_model(self):
        self.window.session_data = None
        self.window.session_path.set("")
        self.window.ontology_path.set(str(self.source.path))
        self.window.model.set("")

        with (
            patch.object(
                self.window,
                "get_session_context",
                side_effect=AssertionError(
                    "Context solicitat la verificare"
                ),
            ) as get_context,
            patch(
                "gui.ontology.window.iter_population_reports",
                side_effect=AssertionError(
                    "Populare pornită la verificare"
                ),
            ) as populate,
        ):
            self.finish_ontology_check(
                self.start_ontology_check()
            )

        get_context.assert_not_called()
        populate.assert_not_called()
        self.assertEqual(
            "consistent", self.window.ontology_result["status"]
        )
        self.assertEqual(1, self.reasoner_mock.call_count)
        self.assertIsNone(self.window.review)

    def test_ontology_check_keeps_unsatisfiable_classes_and_inferences(self):
        self.unsatisfiable_classes = [
            "urn:test:ImpossibleA",
            "urn:test:ImpossibleB",
        ]
        original = self.fake_reasoner

        def reasoner(*args, **kwargs):
            result = original(*args, **kwargs)
            result["inferred_triples"] = [{
                "subject": "<urn:test:item>",
                "predicate": "<urn:test:relation>",
                "object": "<urn:test:inferred-object>",
            }]
            return result

        self.reasoner_mock.side_effect = reasoner
        self.finish_ontology_check(self.start_ontology_check())

        self.assertEqual(
            "consistent", self.window.ontology_result["status"]
        )
        self.assertIn(
            "2 clase nesatisfiabile",
            self.window.ontology_check_status.cget("text"),
        )
        self.assertEqual(
            "darkorange3",
            str(self.window.ontology_check_status.cget("foreground")),
        )
        self.assertIn(
            "<urn:test:inferred-object>",
            self.window.ontology_check_details.get("1.0", "end"),
        )

    def test_ontology_check_distinguishes_inconsistency_from_technical_error(self):
        for status in ("inconsistent", "error"):
            with self.subTest(status=status):
                self.reference_status = status
                self.finish_ontology_check(
                    self.start_ontology_check(force=True)
                )

                self.assertEqual(
                    status, self.window.ontology_result["status"]
                )
                text = self.window.ontology_check_status.cget("text")

                if status == "inconsistent":
                    self.assertIn("inconsistentă", text)
                else:
                    self.assertIn("tehnic", text)
                    self.assertNotIn("inconsistent", text)
                    self.assertIn(
                        "Java indisponibil",
                        self.window.ontology_check_details.get(
                            "1.0", "end"
                        ),
                    )

    def test_ontology_check_result_keeps_the_selection_used_at_start(self):
        args = self.start_ontology_check()
        self.window.reasoner.set("pellet")
        self.finish_ontology_check(args)

        self.assertEqual(
            "hermit", self.window.ontology_result["engine"]
        )
        self.assertIn(
            "nouă verificare",
            self.window.ontology_check_status.cget("text"),
        )

    def test_ontology_check_blocks_other_checks_and_closing(self):
        review = self.checked_review()
        args = self.start_ontology_check()

        self.assertTrue(self.window.busy)
        self.assertEqual(
            "disabled", str(review.recheck_button.cget("state"))
        )

        with patch("gui.ontology.window.Thread") as thread:
            self.window._start()
        thread.assert_not_called()

        with patch("gui.ontology.review.Thread") as thread:
            review._recheck_reasoning()
        thread.assert_not_called()

        with (
            patch.object(self.base.root, "destroy") as destroy,
            patch("gui.workflow_app.messagebox.showinfo") as info,
        ):
            self.app._close()

        destroy.assert_not_called()
        info.assert_called_once()

        self.window.close()
        self.assertTrue(self.window.winfo_exists())
        self.finish_ontology_check(args)

    def test_population_window_does_not_open_without_a_session(self):
        self.window.close()
        self.app.ontology_window = None
        self.app.session = None

        with patch("gui.workflow_app.tk.Toplevel") as dialog:
            self.app._open_ontology()

        dialog.assert_not_called()
        self.assertIsNone(self.app.ontology_window)

    def test_population_window_does_not_open_before_descriptions(self):
        self.window.close()
        self.app.ontology_window = None
        self.app.session = workflow_fixtures.create_session_from_images(
            self.base.paths
        )

        with patch("gui.workflow_app.tk.Toplevel") as dialog:
            self.app._open_ontology()

        dialog.assert_not_called()
        self.assertIsNone(self.app.ontology_window)

    def test_ontology_load_error_finishes_without_running_reasoner(self):
        self.window.ontology_path.set(
            str(self.base.folder / "missing-ontology.ttl")
        )
        self.finish_ontology_check(self.start_ontology_check())

        self.assertIsNone(self.window.ontology_result)
        self.assertIsNotNone(self.window.ontology_error)
        self.assertIn(
            "tehnic",
            self.window.ontology_check_status.cget("text"),
        )
        self.reasoner_mock.assert_not_called()

    def test_population_revisions_survive_window_closing(self):
        review = self.checked_review()
        state = self.app.population_state
        context = self.app._current_population_context()

        self.assertIsNotNone(state)
        entries = state.frames_for(context, self.source)
        self.assertEqual(len(review.frames), len(entries))

        for entry in entries:
            self.assertIs(
                review.revisions[entry.source.analysis_id],
                entry.revision,
            )

        self.window.close()
        self.assertFalse(self.window.winfo_exists())

        self.assertIs(state, self.app.population_state)
        self.assertEqual(
            entries,
            state.frames_for(context, self.source),
        )

    def test_report_failure_does_not_activate_prepared_population(self):
        before = set(self.context.dataset.quads(
            (None, None, None, None)
        ))
        self.assertIsNone(self.app.population_state)

        self.generate()

        with patch(
            "gui.workflow_app.record_population_frames",
            side_effect=ValueError("Raport respins pentru test."),
        ):
            self.finish_generation()

        self.assertIsNone(self.app.population_state)
        self.assertEqual(
            before,
            set(self.context.dataset.quads(
                (None, None, None, None)
            )),
        )
        self.assertTrue(self.window.context_errors)
        self.assertIsNotNone(self.window.review)

if __name__ == "__main__":
    unittest.main()
