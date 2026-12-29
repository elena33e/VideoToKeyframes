"""Textul verificării HermiT arată de ce o selecție nu poate fi confirmată."""

import unittest
from types import SimpleNamespace

from rdflib import Graph, URIRef

from gui.ontology.clip_match_result import format_clip_check
from reasoning.identity import IdentityGraphCheck


CRM = "http://example.org/crm#"


def member(frame_id, name):
    iri = URIRef(f"urn:test:{frame_id}:{name}")
    return SimpleNamespace(
        occurrence_iri=iri,
        individual_iri=iri,
        frame_id=frame_id,
        classes=(),
    )


class ClipCheckTextTest(unittest.TestCase):
    def setUp(self):
        self.context = SimpleNamespace(
            observations=Graph(),
            frame_iris={"frame-1": URIRef("urn:test:f1"), "frame-2": URIRef("urn:test:f2")},
        )
        self.first = member("frame-1", "servet")
        self.second = member("frame-2", "servet")
        group = SimpleNamespace(members=(self.first, self.second))
        self.proposals = SimpleNamespace(groups=(group,))

    def test_baseline_inconsistent_lists_unsatisfiable_instances(self):
        check = IdentityGraphCheck(
            "baseline_inconsistent",
            report={
                "status": "inconsistent",
                "reference": {
                    "status": "consistent",
                    "unsatisfiable_classes": [CRM + "Servet", CRM + "Vas"],
                },
                "candidate": {
                    "status": "inconsistent",
                    "inconsistency_message": "Individul este în Nothing.",
                },
                "asserted_unsatisfiable_types": [{
                    "individual_iri": str(self.first.individual_iri),
                    "class_iri": CRM + "Servet",
                }],
            },
        )

        text = format_clip_check(
            check, self.proposals, self.context, ("0",), "Graful comun este inconsistent",
        )

        self.assertIn("există și fără grupurile selectate", text)
        self.assertIn("clase nesatisfiabile: 2", text)
        self.assertIn("servet [cadrul 1] : Servet", text)
        self.assertIn("Individul este în Nothing.", text)
        self.assertIn("Mesaj HermiT (graful comun):", text)

    def test_incompatible_result_points_to_the_selected_groups(self):
        check = IdentityGraphCheck(
            "incompatible",
            report={
                "status": "inconsistent",
                "reference": {"status": "consistent", "unsatisfiable_classes": []},
                "candidate": {
                    "status": "inconsistent",
                    "inconsistency_message": "Clase disjuncte.",
                },
                "asserted_unsatisfiable_types": [],
            },
        )

        text = format_clip_check(
            check, self.proposals, self.context, ("0",), "Incompatibilă logic",
        )

        self.assertIn(
            "Mesaj HermiT (graful comun cu grupurile selectate):", text,
        )
        self.assertNotIn("există și fără grupurile selectate", text)

    def test_compatible_result_shows_no_contradiction(self):
        check = IdentityGraphCheck(
            "compatible",
            report={
                "status": "consistent",
                "reference": {"status": "consistent", "unsatisfiable_classes": []},
                "candidate": {"status": "consistent"},
                "asserted_unsatisfiable_types": [],
            },
        )

        text = format_clip_check(
            check, self.proposals, self.context, ("0",), "Compatibilă logic",
        )

        self.assertNotIn("există și fără grupurile selectate", text)
        self.assertNotIn("Mesaj HermiT", text)

    def test_technical_error_is_shown(self):
        check = IdentityGraphCheck(
            "error",
            error={"stage": "baseline", "type": "ValueError", "message": "Java lipsește"},
        )

        text = format_clip_check(
            check, self.proposals, self.context, ("0",), "Eroare tehnică la verificare",
        )

        self.assertIn("baseline · ValueError · Java lipsește", text)

    def test_check_without_report_still_gives_a_text(self):
        check = SimpleNamespace(status="compatible")

        text = format_clip_check(
            check, self.proposals, self.context, ("0",), "Compatibilă logic",
        )

        self.assertIn("Verificare HermiT · Compatibilă logic", text)
        self.assertIn("clase nesatisfiabile: 0", text)

    def test_long_lists_are_cut(self):
        classes = []
        for index in range(30):
            classes.append(f"{CRM}Clasa{index:02d}")
        check = IdentityGraphCheck(
            "baseline_inconsistent",
            report={"reference": {"status": "consistent", "unsatisfiable_classes": classes}},
        )

        text = format_clip_check(
            check, self.proposals, self.context, ("0",), "Graful comun este inconsistent",
        )

        self.assertIn("… încă 10", text)


if __name__ == "__main__":
    unittest.main()
