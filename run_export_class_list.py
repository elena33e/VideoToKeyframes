"""Exportă lista claselor ontologiei, folosită la validarea foii de adnotare."""

import argparse

from evaluation.frame_sheet import ontology_classes, write_class_list
from ontology.catalog import load_ontology_with_source


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--ontology", required=True)
    parser.add_argument("--out", required=True)
    arguments = parser.parse_args()

    _source, catalog = load_ontology_with_source(
        arguments.ontology, include_individuals=False,
    )
    classes = ontology_classes(catalog.concepts)
    write_class_list(classes, arguments.out)

    print(f"Clase: {len(classes)}  Fișier: {arguments.out}")


if __name__ == "__main__":
    main()