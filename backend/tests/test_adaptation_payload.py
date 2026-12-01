"""
Tests for the identity merge of adapted payloads
(``app.services.adaptation_payload``).

The adapted payload only carries what the LLM may touch (descriptions,
skills subset). The candidate's identity — name, contact lines,
professional summary — is copied verbatim from the source CV, and an
empty skills list falls back to the source list. These tests pin both
behaviours for the two callers (the runner after validation, and the
export endpoint healing rows persisted before the merge existed).
"""

from app.services.adaptation_payload import merge_source_identity

SOURCE = {
    "full_name": "Juan Perez",
    "email": "juan@example.com",
    "phone": "+57 300 123 4567",
    "location": "Bogota",
    "summary": "Ingeniero de datos con 6 anos de experiencia.",
    "skills": ["Python", "SQL"],
    "experience": [
        {
            "title": "Data Analyst",
            "company": "Acme",
            "dates": "2020-2024",
            "description": "Built Python pipelines for reporting.",
        }
    ],
}


class TestMergeSourceIdentity:
    def test_copies_the_identity_fields_verbatim(self):
        adapted: dict = {"full_name": "Someone Else", "skills": ["Python"], "experience": []}

        merge_source_identity(SOURCE, adapted)

        assert adapted["full_name"] == "Juan Perez"
        assert adapted["email"] == "juan@example.com"
        assert adapted["phone"] == "+57 300 123 4567"
        assert adapted["location"] == "Bogota"
        assert adapted["summary"] == "Ingeniero de datos con 6 anos de experiencia."
        # The rewritten payload survives the merge.
        assert adapted["skills"] == ["Python"]

    def test_empty_source_fields_do_not_blank_the_adapted_ones(self):
        source = dict(SOURCE, email=None, phone="", location=None, summary=None)
        adapted: dict = {"full_name": "Juan", "email": "kept@example.com", "skills": [], "experience": []}

        merge_source_identity(source, adapted)

        assert adapted["email"] == "kept@example.com"
        assert "phone" not in adapted
        assert "location" not in adapted
        assert "summary" not in adapted

    def test_a_missing_source_leaves_the_adapted_untouched(self):
        adapted: dict = {"full_name": "Juan", "skills": [], "experience": []}

        merge_source_identity(None, adapted)

        assert adapted == {"full_name": "Juan", "skills": [], "experience": []}

    def test_empty_skills_fall_back_to_the_source_list(self):
        """An emptied skills list must not erase the HABILIDADES section.

        The usual end state of a strict retry after the model
        paraphrased a skill name: the validator forces the list to
        empty and the exported document lost the section.
        """
        adapted: dict = {"full_name": "Juan", "skills": [], "experience": []}

        merge_source_identity(SOURCE, adapted)

        assert adapted["skills"] == ["Python", "SQL"]

    def test_a_copy_of_the_source_skills_not_a_shared_reference(self):
        adapted: dict = {"full_name": "Juan", "skills": [], "experience": []}

        merge_source_identity(SOURCE, adapted)
        adapted["skills"].append("Kubernetes")

        assert SOURCE["skills"] == ["Python", "SQL"]
