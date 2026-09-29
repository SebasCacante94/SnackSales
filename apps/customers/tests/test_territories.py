"""Tests for the in-memory DIVIPOLA catalog (BR-018).

``apps/customers/territories.py`` reads the official dataset once, at import
time, and serves every department/municipality lookup from memory. These tests
pin the two things the business rules and the cascade rely on: the catalog is
the real, complete dataset, and a lookup resolves the way an Administrator
would expect regardless of how the name was typed.
"""

import unicodedata

import pytest

from apps.customers import territories


class TestCatalogContents:
    """The shipped CSV is the real, complete DIVIPOLA dataset."""

    def test_every_record_is_loaded(self) -> None:
        assert territories.EXPECTED_RECORD_COUNT == 1122
        assert (
            sum(
                len(municipalities)
                for municipalities in territories.MUNICIPALITIES_BY_DEPARTMENT.values()
            )
            == 1122
        )

    def test_colombia_has_thirty_three_departments(self) -> None:
        """32 departments plus the Distrito de Bogotá, which DIVIPOLA lists
        as a department of its own."""
        assert len(territories.DEPARTMENTS) == 33

    def test_bogota_is_a_department_with_its_own_municipality(self) -> None:
        """The one department name that contains a comma, and the only place a
        department and its single municipality share a name. Its punctuation is
        part of the name and must survive intact."""
        assert territories.municipalities_for("BOGOTÁ, D.C.") == ("BOGOTÁ, D.C.",)

    def test_departments_are_listed_alphabetically(self) -> None:
        assert list(territories.DEPARTMENTS) == sorted(territories.DEPARTMENTS)

    def test_municipalities_are_listed_alphabetically(self) -> None:
        for (
            department,
            municipalities,
        ) in territories.MUNICIPALITIES_BY_DEPARTMENT.items():
            assert list(municipalities) == sorted(municipalities), department

    def test_no_two_municipalities_of_one_department_collapse_together(self) -> None:
        """A municipality lookup must be unambiguous inside its department.

        ``canonical_municipality`` matches on the normalized form, so two
        municipalities of the same department differing only in accents or case
        (say ``SAN JOSE`` and ``San José``) would make the first match
        arbitrary. The loader only rejects *exact* duplicates, so this
        normalized collision is the one shape of bad data it would not catch
        by itself, and it needs its own guard.
        """
        for (
            department,
            municipalities,
        ) in territories.MUNICIPALITIES_BY_DEPARTMENT.items():
            normalized = [territories.normalize(m) for m in municipalities]
            assert len(normalized) == len(set(normalized)), department

    def test_some_municipality_names_repeat_across_departments(self) -> None:
        """Municipality names are NOT unique across the country, which is why
        they are always resolved against a department. If this ever stopped
        holding the data would still be valid, but the cascade's justification
        would be gone."""
        owners: dict[str, set[str]] = {}
        for (
            department,
            municipalities,
        ) in territories.MUNICIPALITIES_BY_DEPARTMENT.items():
            for municipality in municipalities:
                owners.setdefault(municipality, set()).add(department)
        assert len(owners) < 1122, "expected some municipality names to repeat"


class TestNormalize:
    """Comparison is case- and accent-insensitive."""

    @pytest.mark.parametrize(
        "typed",
        ["MEDELLÍN", "medellín", "Medellín", "MEDELLIN", "  medellín  "],
    )
    def test_typed_variants_collapse_to_one_key(self, typed: str) -> None:
        assert territories.normalize(typed) == "MEDELLIN"

    def test_it_leaves_a_name_without_accents_untouched(self) -> None:
        assert territories.normalize("Quindio") == "QUINDIO"

    def test_it_is_idempotent(self) -> None:
        once = territories.normalize("Bogotá, D.C.")
        assert territories.normalize(once) == once

    def test_it_matches_python_normalization(self) -> None:
        """The browser filter mirrors this function, so both sides must agree
        on what "the same name" means."""
        for name in ("MEDELLÍN", "CÚRCUTA", "BOGOTÁ, D.C."):
            expected = "".join(
                char
                for char in unicodedata.normalize("NFKD", name.strip().upper())
                if not unicodedata.combining(char)
            )
            assert territories.normalize(name) == expected


class TestMunicipalitiesFor:
    """Looking a department's municipalities up by a typed name."""

    def test_returns_the_department_municipalities(self) -> None:
        municipalities = territories.municipalities_for("ANTIOQUIA")

        assert "MEDELLÍN" in municipalities
        assert "ENVIGADO" in municipalities
        assert len(municipalities) == 125

    @pytest.mark.parametrize(
        "typed", ["ANTIOQUIA", "antioquia", "  Antioquia  ", "ANTIOQUÍA"]
    )
    def test_matches_however_the_name_was_typed(self, typed: str) -> None:
        assert territories.municipalities_for(typed) == territories.municipalities_for(
            "ANTIOQUIA"
        )

    def test_unknown_department_returns_empty(self) -> None:
        assert territories.municipalities_for("ATLANTIDA") == ()

    def test_blank_department_returns_empty(self) -> None:
        assert territories.municipalities_for("") == ()


class TestCanonicalDepartment:
    """Resolving the catalog's own spelling of a department."""

    @pytest.mark.parametrize("typed", ["antioquia", "ANTIOQUIA", "  Antioquia "])
    def test_returns_the_catalog_spelling(self, typed: str) -> None:
        assert territories.canonical_department(typed) == "ANTIOQUIA"

    def test_returns_none_for_an_unknown_department(self) -> None:
        assert territories.canonical_department("Narnia") is None

    def test_returns_none_for_blank(self) -> None:
        assert territories.canonical_department("   ") is None


class TestCanonicalMunicipality:
    """A municipality is only ever resolved relative to a department."""

    @pytest.mark.parametrize("typed", ["medellín", "MEDELLIN", " Medellín "])
    def test_returns_the_catalog_spelling(self, typed: str) -> None:
        assert territories.canonical_municipality("ANTIOQUIA", typed) == "MEDELLÍN"

    def test_same_name_in_another_department_resolves_there(self) -> None:
        """``ARMENIA`` is a real municipality in two departments, so the
        department is what decides which one is meant."""
        assert territories.canonical_municipality("ANTIOQUIA", "ARMENIA") == "ARMENIA"
        assert territories.canonical_municipality("QUINDÍO", "ARMENIA") == "ARMENIA"
        assert territories.canonical_municipality("CALDAS", "ARMENIA") is None, (
            "ARMENIA is not in Caldas; the pair must not resolve"
        )

    def test_returns_none_when_the_municipality_does_not_exist(self) -> None:
        assert territories.canonical_municipality("ANTIOQUIA", "Gotham") is None

    def test_returns_none_for_an_unknown_department(self) -> None:
        assert territories.canonical_municipality("NARNIA", "MEDELLÍN") is None

    def test_returns_none_for_blank(self) -> None:
        assert territories.canonical_municipality("ANTIOQUIA", "  ") is None
