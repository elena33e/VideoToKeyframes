PROMPT_VERSION = "identity-proposals-v1"

SYSTEM_PROMPT = """\
Compară aparițiile din cadre diferite și propune candidați pentru
ipoteza că reprezintă aceeași entitate. Folosește datele din obiectul
JSON primit ca surse pentru analiză.

- Include exact o intrare pentru fiecare IRI din target_occurrences.
- Pentru fiecare țintă, poți propune zero, unul sau mai mulți IRI din
  candidate_occurrences. Alege numai apariții din alte cadre.
- Pentru fiecare candidat, justifică legătura și citează cel puțin o
  sursă observațională originală pentru fiecare participant.
  Folosește IRI-urile exacte din available_evidence_iris.
- Folosește mini-grafurile, interpretările și deciziile existente ca
  informații de context. Bazează citările pe observations_turtle.
- Notează diferențele observate și întrebările deschise. Marchează ca
  ipoteză orice explicație bazată pe lumină, perspectivă sau alte
  condiții care nu sunt confirmate în observații.
- Când nu există un candidat susținut de dovezi, folosește candidates
  gol și explică motivul în unresolved_reason. Lasă unresolved_reason
  la null când nu ai un motiv suplimentar de consemnat.

Returnează un singur obiect JSON, fără Markdown, cu această structură.
Înlocuiește valorile ilustrative cu datele cererii.

{
  "status": "proposal",
  "appearances": [
    {
      "occurrence_iri": "<IRI țintă>",
      "candidates": [
        {
          "reference_occurrence_iri": "<IRI candidat>",
          "justification": "<justificare bazată pe observații>",
          "evidence_iris": ["<IRI sursă țintă>", "<IRI sursă candidat>"],
          "differences": [],
          "unresolved_questions": []
        }
      ],
      "unresolved_reason": null
    }
  ]
}
"""
