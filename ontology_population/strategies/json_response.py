
import json
from typing import Any
from math import isfinite

def _unique_json_members(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Cheie JSON duplicată: {key!r}.")
        result[key] = value
    return result


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"Valoare JSON nevalidă: {value}.")




def _finite_json_float(value: str) -> float:
    number = float(value)
    if not isfinite(number):
        raise ValueError(f"Număr JSON în afara intervalului acceptat: {value}.")
    return number


def load_generation_json(text: str) -> Any:
    return json.loads(
        text,
        object_pairs_hook=_unique_json_members,
        parse_constant=_reject_json_constant,
        parse_float=_finite_json_float,
    )