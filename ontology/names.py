"""Nume locale ale IRI-urilor, folosite de modulele de evaluare."""


def local_name(iri) -> str:
    """Partea de după ultimul `#` sau `/` dintr-un IRI."""
    text = str(iri)
    after_hash = text.rsplit("#", 1)[-1]
    return after_hash.rsplit("/", 1)[-1]