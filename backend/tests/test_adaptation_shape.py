"""
Tests for the adaptation shape guard.

The honesty validator checks provenance: every word of the rewrite must
come from the source CV. It cannot see that a rewrite turned
"Reduced the billing cycle 40% by automating the reconciliation" into
"Billing automation" — honest, and useless. These tests pin the
completeness gate that closes that gap, and the repair that rebuilds
the document from the candidate's own words when the model will not
behave.
"""

from app.services.adaptation_shape import (
    check_description_shape,
    repair_from_source,
)

SOURCE = {
    "full_name": "Ana Torres",
    "skills": ["Python", "FastAPI"],
    "experience": [
        {
            "title": "Data Analyst",
            "company": "Acme",
            "dates": "2020-2024",
            "description": (
                "Reduced the billing cycle 40% by automating the monthly "
                "reconciliation with Python scripts"
            ),
        }
    ],
}


def _adapted(description: str, **overrides) -> dict:
    adapted = {
        "full_name": "Ana Torres",
        "skills": ["Python"],
        "experience": [
            {
                "title": "Data Analyst",
                "company": "Acme",
                "dates": "2020-2024",
                "description": description,
            }
        ],
    }
    adapted.update(overrides)
    return adapted


class TestCheckDescriptionShape:
    def test_flags_a_rewrite_that_collapses_the_bullets(self):
        violations = check_description_shape(SOURCE, _adapted("Billing automation"))

        assert len(violations) == 1
        assert "Data Analyst" in violations[0]
        # El mensaje le dice al modelo qué hacer, no solo qué falló.
        assert "full sentence" in violations[0]

    def test_flags_an_empty_description(self):
        violations = check_description_shape(SOURCE, _adapted(""))

        assert len(violations) == 1
        assert "empty" in violations[0]

    def test_accepts_a_rewrite_that_keeps_the_bullets(self):
        violations = check_description_shape(
            SOURCE,
            _adapted(
                "Cut the billing cycle 40% by automating the monthly "
                "reconciliation with Python scripts"
            ),
        )
        assert violations == []

    def test_a_terse_source_has_nothing_to_protect(self):
        terse = {
            "full_name": "Ana Torres",
            "experience": [
                {
                    "title": "Intern",
                    "company": "Acme",
                    "dates": "2023",
                    "description": "Supported the team",
                }
            ],
        }
        adapted = {
            "full_name": "Ana Torres",
            "experience": [
                {
                    "title": "Intern",
                    "company": "Acme",
                    "dates": "2023",
                    "description": "Supported the team",
                }
            ],
        }
        assert check_description_shape(terse, adapted) == []

    def test_a_source_without_bullets_is_not_flagged(self):
        source = {
            "full_name": "Ana Torres",
            "experience": [
                {"title": "Data Analyst", "company": "Acme", "dates": "", "description": ""}
            ],
        }
        assert check_description_shape(source, _adapted("")) == []

    def test_the_entries_are_paired_by_title_and_company(self):
        source = {
            "full_name": "Ana Torres",
            "experience": [
                {
                    "title": "Data Analyst",
                    "company": "Acme",
                    "dates": "2020-2024",
                    "description": "Reduced the billing cycle 40% by automating it",
                },
                {
                    "title": "Backend Engineer",
                    "company": "Globex",
                    "dates": "2024",
                    "description": "Built the public API for the billing product",
                },
            ],
        }
        adapted = {
            "full_name": "Ana Torres",
            "experience": [
                {
                    "title": "Backend Engineer",
                    "company": "Globex",
                    "dates": "2024",
                    "description": "Built the public API for the billing product",
                },
                {
                    "title": "Data Analyst",
                    "company": "Acme",
                    "dates": "2020-2024",
                    "description": "Billing automation",
                },
            ],
        }
        violations = check_description_shape(source, adapted)
        assert len(violations) == 1
        assert "Data Analyst" in violations[0]


class TestRepairFromSource:
    def test_restores_the_degraded_description_from_the_source(self):
        repaired = repair_from_source(SOURCE, _adapted("Billing automation"))

        assert (
            repaired["experience"][0]["description"]
            == SOURCE["experience"][0]["description"]
        )

    def test_keeps_a_description_that_did_not_degrade(self):
        good = "Cut the billing cycle 40% by automating the reconciliation"
        repaired = repair_from_source(SOURCE, _adapted(good))

        assert repaired["experience"][0]["description"] == good

    def test_restores_the_metadata_from_the_source(self):
        adapted = _adapted("Billing automation")
        adapted["full_name"] = "A. Torres"
        adapted["experience"][0]["company"] = "ACME Corp"

        repaired = repair_from_source(SOURCE, adapted)

        assert repaired["full_name"] == "Ana Torres"
        assert repaired["experience"][0]["company"] == "Acme"

    def test_does_not_mutate_the_input(self):
        adapted = _adapted("Billing automation")
        repair_from_source(SOURCE, adapted)
        assert adapted["experience"][0]["description"] == "Billing automation"

    def test_a_repaired_payload_passes_the_honesty_validator(self):
        from app.services.adaptation_validator import validate_adaptation

        repaired = repair_from_source(SOURCE, _adapted("Billing automation"))
        validation = validate_adaptation(SOURCE, repaired)

        assert validation.ok, validation.violations
