"""Teste pentru identitate, fără imagini locale sau apeluri API."""

import unittest
from dataclasses import replace

from rdflib import (
    Dataset,
    Literal,
    Namespace,
    OWL,
    RDF,
    RDFS,
    URIRef,
)
from rdflib.compare import isomorphic

from interpretation.config import OBSERVATION_NAMESPACE
from interpretation.observations import FrameObservation
from session_context.graph import (
    build_session_context,
    entities_for_frame,
)
from session_context.identity.models import (
    IdentityDecision,
    TrackedObject,
)
from session_context.identity.graph import (
    object_for_occurrence,
    record_identity_decision,
)

import tempfile
from pathlib import Path
from unittest.mock import patch

from session_context.persistence import (
    load_session_context,
    save_session_context,
)
from session_context.characteristics.comparison import (
    characteristics_for_occurrence,
)
from session_context.store import SessionStore

CTX = Namespace(OBSERVATION_NAMESPACE)


class SessionIdentityTest(unittest.TestCase):
    def setUp(self):
        frames = []

        for index, color in enumerate(
            ("albastru", "roșu", "verde"), 1
        ):
            frame_id = f"frame-{index}"

            saved = FrameObservation.model_validate({
                "schema_version": "1.2",
                "frame_id": frame_id,
                "scene_index": None,
                "image_sha256": "0" * 64,
                "created_at": "2026-01-01T00:00:00+00:00",
                "prompt_version": "test",
                "requested_model": "test",
                "resolved_model": "test",
                "provider": "test",
                "api_request_id": None,
                "elapsed_seconds": 0.0,
                "parameters": {},
                "usage": {},
                "observation": {
                    "description": "Cadru sintetic.",
                    "entities": [{
                        "id": "e1",
                        "name": "obiect",
                        "characteristics": [{
                            "name": "culoare",
                            "value": color,
                            "uncertain": index == 3,
                        }],
                        "location": "centru",
                        "visibility": "partial",
                        "uncertain": False,
                    }],
                    "relations": [],
                    "actions": [],
                    "visible_text": [],
                    "uncertainties": (
                        ["Culoare neclară."] if index == 3 else []
                    ),
                },
            }).to_jsonld()

            frames.append({
                "frame_id": frame_id,
                "description_status": "completed",
                "observation": saved,
            })

        self.context = build_session_context({
            "session_id": "identity-test",
            "frames": frames,
        })

        self.a, self.b, self.c = (
            entities_for_frame(
                self.context, f"frame-{index}"
            )[0]
            for index in range(1, 4)
        )

        self.original_observations = set(
            self.context.observations
        )
        self.tracked = TrackedObject(
            session_id=self.context.session_id
        )

    def decision(self, left, right, outcome, **kwargs):
        return IdentityDecision(
            session_id=self.context.session_id,
            left_occurrence_iri=str(left),
            right_occurrence_iri=str(right),
            outcome=outcome,
            decided_by="test_user",
            justification="Decizie manuală de test.",
            **kwargs,
        )

    def confirm(self, left, right):
        decision = self.decision(
            left,
            right,
            "same_object",
            object_id=self.tracked.object_id,
        )
        record_identity_decision(
            self.context,
            decision,
            new_object=self.tracked,
        )
        return decision

    def assert_rejected(self, decision, **kwargs):
        before = set(self.context.identities)

        with self.assertRaises(ValueError):
            record_identity_decision(
                self.context, decision, **kwargs
            )

        self.assertEqual(
            before, set(self.context.identities)
        )
        self.assertEqual(
            self.original_observations,
            set(self.context.observations),
        )

    def test_confirmation_preserves_observed_states(self):
        self.confirm(self.a, self.b)
        target = object_for_occurrence(
            self.context, self.a
        )

        self.assertIsNotNone(target)
        self.assertEqual(
            target,
            object_for_occurrence(self.context, self.b),
        )

        record_identity_decision(
            self.context,
            self.decision(
                self.b,
                self.c,
                "same_object",
                object_id=self.tracked.object_id,
            ),
        )

        self.assertEqual(
            target,
            object_for_occurrence(self.context, self.c),
        )
        self.assertEqual(
            self.original_observations,
            set(self.context.observations),
        )
        self.assertFalse(list(
            self.context.identities.triples(
                (None, OWL.sameAs, None)
            )
        ))

    def test_different_and_unresolved_do_not_create_associations(self):
        for outcome in ("different_objects", "unresolved"):
            with self.subTest(outcome=outcome):
                decision_iri = record_identity_decision(
                    self.context,
                    self.decision(self.a, self.b, outcome),
                )

                self.assertIn(
                    (
                        decision_iri,
                        CTX.identityOutcome,
                        Literal(outcome),
                    ),
                    self.context.identities,
                )
                self.assertIsNone(
                    object_for_occurrence(self.context, self.a)
                )
                self.assertIsNone(
                    object_for_occurrence(self.context, self.b)
                )
                self.assertFalse(list(
                    self.context.identities.subjects(
                        RDF.type, CTX.TrackedObject
                    )
                ))

    def test_unresolved_does_not_revoke_an_existing_association(self):
        self.confirm(self.a, self.b)
        target = object_for_occurrence(
            self.context, self.a
        )

        record_identity_decision(
            self.context,
            self.decision(self.a, self.b, "unresolved"),
        )

        self.assertEqual(
            target,
            object_for_occurrence(self.context, self.a),
        )
        self.assertEqual(
            target,
            object_for_occurrence(self.context, self.b),
        )

    def test_replay_is_idempotent_and_record_cannot_be_overwritten(self):
        decision = self.confirm(self.a, self.b)
        before = set(self.context.identities)

        record_identity_decision(self.context, decision)

        self.assertEqual(
            before, set(self.context.identities)
        )

        changed = IdentityDecision.model_validate({
            **decision.model_dump(),
            "justification": "Alt conținut cu același identificator.",
        })
        self.assert_rejected(changed)

    def test_direct_conflicts_leave_no_partial_changes(self):
        self.confirm(self.a, self.b)

        self.assert_rejected(
            self.decision(
                self.a, self.b, "different_objects"
            )
        )

        other = TrackedObject(
            session_id=self.context.session_id
        )
        self.assert_rejected(
            self.decision(
                self.b,
                self.c,
                "same_object",
                object_id=other.object_id,
            ),
            new_object=other,
        )

    def test_rejected_pair_blocks_indirect_association(self):
        record_identity_decision(
            self.context,
            self.decision(
                self.a, self.c, "different_objects"
            ),
        )
        self.confirm(self.a, self.b)

        for left, right in (
            (self.b, self.c),
            (self.c, self.b),
        ):
            with self.subTest(left=left, right=right):
                self.assert_rejected(
                    self.decision(
                        left,
                        right,
                        "same_object",
                        object_id=self.tracked.object_id,
                    )
                )

    def test_invalid_references_and_sessions_are_rejected(self):
        base = self.decision(
            self.a, self.b, "unresolved"
        )

        for changes in (
            {"session_id": "another-session"},
            {"right_occurrence_iri": "urn:test:unknown"},
        ):
            with self.subTest(changes=changes):
                invalid = IdentityDecision.model_validate({
                    **base.model_dump(),
                    **changes,
                })
                self.assert_rejected(invalid)

        self.assert_rejected(
            self.decision(
                self.a,
                self.b,
                "same_object",
                object_id=self.tracked.object_id,
            )
        )

        foreign = TrackedObject(
            session_id="another-session"
        )
        self.assert_rejected(
            self.decision(
                self.a,
                self.b,
                "same_object",
                object_id=foreign.object_id,
            ),
            new_object=foreign,
        )

    def test_rdf_round_trip_preserves_identifiers_and_graphs(self):
        decision = self.confirm(self.a, self.b)

        dataset = Dataset().parse(
            data=self.context.dataset.serialize(format="trig"),
            format="trig",
        )
        restored = replace(
            self.context, dataset=dataset
        )

        self.assertTrue(isomorphic(
            self.context.observations,
            restored.observations,
        ))
        self.assertEqual(
            set(self.context.identities),
            set(restored.identities),
        )
        self.assertEqual(
            object_for_occurrence(self.context, self.a),
            object_for_occurrence(restored, self.a),
        )

        before = set(restored.identities)

        record_identity_decision(restored, decision)
        record_identity_decision(
            restored,
            decision,
            new_object=self.tracked,
        )

        self.assertEqual(
            before, set(restored.identities)
        )

    def test_context_file_preserves_graphs_and_identifiers(self):
        decision = self.confirm(self.a, self.b)
        record_identity_decision(
            self.context,
            self.decision(self.b, self.c, "unresolved"),
        )
        record_identity_decision(
            self.context,
            self.decision(self.a, self.c, "different_objects"),
        )
        before = set(self.context.dataset.quads((None, None, None, None)))

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "context.trig"
            save_session_context(self.context, path)
            restored = load_session_context(
                path,
                expected_session_id=self.context.session_id,
                expected_source_sha256=self.context.source_sha256,
            )

            for expected in (
                {"expected_session_id": "another-session"},
                {"expected_source_sha256": "f" * 64},
            ):
                with self.subTest(expected=expected):
                    with self.assertRaises(ValueError):
                        load_session_context(path, **expected)

        self.assertEqual(self.context.frame_iris, restored.frame_iris)
        self.assertEqual(
            self.context.observations_iri, restored.observations_iri
        )
        self.assertEqual(
            self.context.identities_iri, restored.identities_iri
        )
        self.assertTrue(isomorphic(
            self.context.observations, restored.observations
        ))
        self.assertEqual(
            set(self.context.identities), set(restored.identities)
        )
        self.assertEqual(
            before, set(self.context.dataset.quads((None, None, None, None)))
        )
        self.assertEqual(
            object_for_occurrence(self.context, self.a),
            object_for_occurrence(restored, self.b),
        )

        record_identity_decision(
            restored, decision, new_object=self.tracked
        )
        self.assertEqual(
            set(self.context.identities), set(restored.identities)
        )

    def test_context_file_rejects_invalid_association(self):
        self.confirm(self.a, self.b)

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "context.trig"
            save_session_context(self.context, path)
            dataset = Dataset().parse(
                data=path.read_text(encoding="utf-8"), format="trig"
            )
            dataset.graph(self.context.identities_iri).add((
                self.a, CTX.associatedObject, URIRef("urn:test:unknown")
            ))
            path.write_text(
                dataset.serialize(format="trig"), encoding="utf-8"
            )

            with self.assertRaises(ValueError):
                load_session_context(path)

    def test_context_failed_replacement_preserves_existing_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "context.trig"
            save_session_context(self.context, path)
            before = path.read_bytes()

            with patch("pathlib.Path.replace", side_effect=OSError("test")):
                with self.assertRaises(OSError):
                    save_session_context(self.context, path)

            self.assertEqual(before, path.read_bytes())
            self.assertEqual(
                [], list(Path(directory).glob(".session_context_*.tmp"))
            )

    def test_store_autosave_keeps_previous_state_and_restores(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SessionStore(directory)
            session_id = self.context.session_id
            fingerprint = self.context.source_sha256

            self.assertIsNone(store.load(session_id, fingerprint))

            path = store.autosave(self.context)
            backup = path.with_name(path.name + ".bak")
            first_text = path.read_text(encoding="utf-8")

            self.assertFalse(backup.exists())

            self.confirm(self.a, self.b)
            store.autosave(self.context)

            self.assertEqual(
                first_text, backup.read_text(encoding="utf-8")
            )

            restored = store.load(session_id, fingerprint)

            self.assertEqual(
                set(self.context.identities), set(restored.identities)
            )

            protected = SessionStore(directory, [path])

            with self.assertRaises(ValueError):
                protected.autosave(self.context)


    def _set_characteristics(self, occurrence, *items):
        graph = self.context.observations
        graph.remove((occurrence, CTX.characteristics, None))

        for index, (name, value, uncertain) in enumerate(items):
            node = URIRef(f"{occurrence}/comparison-test/{index}")
            graph.remove((node, None, None))

            graph.add((occurrence, CTX.characteristics, node))
            graph.add((node, RDF.type, CTX.CharacteristicObservation))
            graph.add((node, RDFS.label, Literal(name)))
            graph.add((node, CTX.characteristicValue, Literal(value)))

            if uncertain is not None:
                graph.add((node, CTX.uncertain, Literal(uncertain)))

    def test_characteristics_are_read_with_name_value_and_marker(self):
        self._set_characteristics(
            self.a,
            ("culoare", "albastru", False),
            ("formă", "rotundă", None),
        )

        result = characteristics_for_occurrence(self.context, self.a)

        self.assertEqual(2, len(result))

        first = result[0]
        self.assertEqual("culoare", first.name)
        self.assertEqual("albastru", first.value)
        self.assertIs(False, first.uncertain)
        self.assertIn(
            (self.a, CTX.characteristics, first.iri),
            self.context.observations,
        )

        second = result[1]
        self.assertEqual("formă", second.name)
        self.assertEqual("rotundă", second.value)
        self.assertIsNone(second.uncertain)

    def test_characteristics_do_not_modify_observations_or_decisions(self):
        self.confirm(self.a, self.b)
        before = set(
            self.context.dataset.quads((None, None, None, None))
        )

        characteristics_for_occurrence(self.context, self.a)

        self.assertEqual(
            before,
            set(self.context.dataset.quads((None, None, None, None))),
        )

    def test_unknown_occurrence_is_rejected(self):
        with self.assertRaises(ValueError):
            characteristics_for_occurrence(
                self.context,
                URIRef("urn:test:unknown"),
            )

    def test_invalid_uncertainty_marker_is_rejected(self):
        self._set_characteristics(
            self.a, ("culoare", "albastru", False)
        )
        node = URIRef(f"{self.a}/comparison-test/0")
        self.context.observations.set((
            node, CTX.uncertain, Literal("da")
        ))

        with self.assertRaises(ValueError):
            characteristics_for_occurrence(self.context, self.a)

    def test_legacy_features_are_not_characteristics(self):
        self._set_characteristics(self.a)
        self.context.observations.add((
            self.a,
            CTX.features,
            Literal("culoare albastră"),
        ))

        result = characteristics_for_occurrence(self.context, self.a)

        self.assertEqual((), result)




if __name__ == "__main__":
    unittest.main()