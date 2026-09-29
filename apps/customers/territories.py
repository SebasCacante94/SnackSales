"""Canonical catalog of Colombian territories (DIVIPOLA), held in memory.

The official DIVIPOLA dataset shipped in ``data/divipola.csv`` is the single
source of truth for the department/municipality pair a Client may carry
(BR-018). It is read once, at import time, into plain dictionaries: there is
no database table, no generated JSON artifact and no second copy of the names
to keep in sync. The catalog is therefore always available, and validating a
write never touches the database.

This module owns *facts and lookups only*. What an invalid pair means, and
which typed error rejects it, is a business rule and lives in ``services.py``.

Two conventions are worth knowing before using it:

- Lookups normalize the input (uppercase, accents stripped) because an
  Administrator may type ``medellin``, ``Medellín`` or ``MEDELLIN``. The
  *stored* value is always the canonical spelling from the CSV, so a Client's
  row matches the catalog exactly instead of carrying a second spelling.
- Municipality names are **not** globally unique: 67 names such as
  ``LA UNION`` belong to more than one department. A municipality is therefore
  always resolved *relative to* a department, never on its own, which is why
  the UI offers a cascade and not one flat list.

The shipped file is checked against the invariants the rules above rely on
(fixed record count, one unique code per record, one unique pair per record).
A catalog that no longer matches its own contract raises at process start,
rather than silently accepting a bad pair months later.
"""

from __future__ import annotations

import csv
import unicodedata
from pathlib import Path

DIVIPOLA_CSV_PATH = Path(__file__).resolve().parent / "data" / "divipola.csv"

CODE_COLUMN = "Código Municipio"
DEPARTMENT_COLUMN = "Nombre Departamento"
MUNICIPALITY_COLUMN = "Nombre Municipio"

EXPECTED_RECORD_COUNT = 1122


def normalize(value: str) -> str:
    """Return ``value`` in the form used to compare catalog names.

    Uppercasing, dropping the combining accents (``MEDELLÍN`` ->
    ``MEDELLIN``) and trimming makes a lookup insensitive to how the
    Administrator typed the name, which is the only reason a free-typed value
    can be matched at all. Trimming belongs here rather than at each call site
    so the browser's copy of this rule can be a single expression too.

    Args:
        value: The raw name as typed or as read from the CSV.

    Returns:
        The trimmed, uppercase, accent-free comparison form.
    """
    decomposed = unicodedata.normalize("NFKD", value.strip().upper())
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def _read_catalog() -> dict[str, tuple[str, ...]]:
    """Read the official CSV once and index its municipalities by department.

    Every row must carry a code, a department and a municipality; codes and
    department/municipality pairs must be unique, and the record count must
    match ``EXPECTED_RECORD_COUNT``. Anything else means the shipped data no
    longer honors the contract this module documents, and the process refuses
    to start rather than validating writes against a catalog that lies.

    Returns:
        A mapping of canonical department name to its municipalities, sorted
        alphabetically within each department.

    Raises:
        ValueError: If the CSV is missing a column, a value, or uniqueness,
            or if its record count does not match the expected one.
    """
    municipalities: dict[str, list[str]] = {}
    seen_codes: set[str] = set()
    record_count = 0

    with DIVIPOLA_CSV_PATH.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            record_count += 1
            code = (row[CODE_COLUMN] or "").strip()
            department = (row[DEPARTMENT_COLUMN] or "").strip()
            municipality = (row[MUNICIPALITY_COLUMN] or "").strip()

            if not code or not department or not municipality:
                raise ValueError(
                    f"{DIVIPOLA_CSV_PATH.name}: registro incompleto en la fila "
                    f"{record_count} (código, departamento o municipio vacío)."
                )
            if code in seen_codes:
                raise ValueError(
                    f"{DIVIPOLA_CSV_PATH.name}: código de municipio duplicado "
                    f"{code!r} en la fila {record_count}."
                )
            seen_codes.add(code)

            bucket = municipalities.setdefault(department, [])
            if municipality in bucket:
                raise ValueError(
                    f"{DIVIPOLA_CSV_PATH.name}: par departamento/municipio "
                    f"duplicado ({department!r}, {municipality!r})."
                )
            bucket.append(municipality)

    if record_count != EXPECTED_RECORD_COUNT:
        raise ValueError(
            f"{DIVIPOLA_CSV_PATH.name}: se esperaban {EXPECTED_RECORD_COUNT} "
            f"registros y se leyeron {record_count}."
        )

    return {
        department: tuple(sorted(bucket))
        for department, bucket in sorted(municipalities.items())
    }


MUNICIPALITIES_BY_DEPARTMENT: dict[str, tuple[str, ...]] = _read_catalog()

DEPARTMENTS: tuple[str, ...] = tuple(MUNICIPALITIES_BY_DEPARTMENT)

# Built once alongside the catalog so a lookup never rescans the departments.
_CANONICAL_DEPARTMENT_BY_NORMALIZED: dict[str, str] = {
    normalize(department): department for department in MUNICIPALITIES_BY_DEPARTMENT
}

# Same idea one level down, for the department each municipality belongs to.
_MUNICIPALITIES_BY_NORMALIZED_DEPARTMENT: dict[str, tuple[str, ...]] = {
    normalize(department): municipalities
    for department, municipalities in MUNICIPALITIES_BY_DEPARTMENT.items()
}


def municipalities_for(department: str) -> tuple[str, ...]:
    """Return the canonical municipalities that belong to ``department``.

    Args:
        department: A department name as typed; matched case- and
            accent-insensitively.

    Returns:
        The department's canonical municipality names, or an empty tuple when
        the department is not in the catalog.
    """
    return _MUNICIPALITIES_BY_NORMALIZED_DEPARTMENT.get(normalize(department), ())


def canonical_department(value: str) -> str | None:
    """Return the catalog's spelling of a department, or None if unknown.

    Args:
        value: A department name as typed.

    Returns:
        The canonical department name from the CSV, or ``None`` when the
        catalog has no such department.
    """
    return _CANONICAL_DEPARTMENT_BY_NORMALIZED.get(normalize(value))


def canonical_municipality(department: str, municipality: str) -> str | None:
    """Return the catalog's spelling of a municipality within a department.

    A municipality is only ever resolved against a department, because 67
    names in the catalog belong to more than one department. A ``None`` result
    therefore means "no such municipality in that department", which covers
    both a name that does not exist at all and a name that exists somewhere
    else in the country.

    Args:
        department: A department name as typed.
        municipality: A municipality name as typed.

    Returns:
        The canonical municipality name from the CSV, or ``None`` when the
        pair is not in the catalog.
    """
    wanted = normalize(municipality)
    return next(
        (
            candidate
            for candidate in municipalities_for(department)
            if normalize(candidate) == wanted
        ),
        None,
    )
