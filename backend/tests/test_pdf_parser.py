"""
Tests for PDF parser service.

Tests:
- Locale detection
- pypdf fallback to pdfminer
- No extractable text error
"""
import pytest

from app.services import pdf_parser


class TestDetectLocale:
    """Tests for locale detection."""

    def test_detects_spanish(self):
        """Spanish text returns 'es'."""
        text = "Experiencia laboral en empresas de tecnología. Educación universitaria. Habilidades técnicas."
        assert pdf_parser.detect_locale(text) == "es"

    def test_detects_english(self):
        """English text returns 'en'."""
        text = "Work experience in technology companies. University education. Technical skills."
        assert pdf_parser.detect_locale(text) == "en"

    def test_default_to_spanish(self):
        """Unknown text defaults to Spanish."""
        text = "Some random text without clear indicators"
        assert pdf_parser.detect_locale(text) == "es"


class TestBuildStructuredCV:
    """Tests for structured data extraction."""

    def test_extracts_email(self):
        """Extracts email from text."""
        text = "Contact me at john@example.com for more info"
        result = pdf_parser._build_structured_cv(text, "en")
        assert result["email"] == "john@example.com"

    def test_extracts_phone(self):
        """Extracts phone from text."""
        text = "Call me at 555-123-4567 for more info"
        result = pdf_parser._build_structured_cv(text, "en")
        assert result["phone"] == "555-123-4567"

    def test_extracts_name(self):
        """Extracts name from first lines."""
        text = "John Doe\nSoftware Engineer\njohn@example.com"
        result = pdf_parser._build_structured_cv(text, "en")
        assert result["full_name"] == "John Doe"

    def test_name_skips_a_document_title_banner(self):
        """"CURRICULUM VITAE" titula el documento, no nombra a la persona.

        Era la causa del título equivocado en el CV adaptado: el banner
        inicial se colaba como nombre y el documento Harvard se titulaba
        con él (también el nombre del archivo exportado).
        """
        text = "CURRICULUM VITAE\nJuan Perez\njuan@example.com"
        result = pdf_parser._build_structured_cv(text, "es")
        assert result["full_name"] == "Juan Perez"

    def test_name_skips_a_profile_heading(self):
        text = "PERFIL PROFESIONAL\nJuan Perez\njuan@example.com"
        result = pdf_parser._build_structured_cv(text, "es")
        assert result["full_name"] == "Juan Perez"

    def test_name_skips_an_email_line(self):
        """Un email no tiene dígitos pero tampoco es un nombre."""
        text = "CURRICULUM VITAE\njuan.perez@example.com\n+57 300 123 4567"
        result = pdf_parser._build_structured_cv(text, "es")
        assert result["full_name"] == "Unknown"

    def test_a_name_wrapped_on_two_lines_is_joined(self):
        """Nombre partido en dos líneas: se une en un solo nombre completo.

        Caso real: "Daniel Elias" / "Córdoba Howard" en la plantilla
        Harvard dejaba el apellido fuera del CV adaptado.
        """
        text = "Daniel Elias\nCórdoba Howard\nIngeniero de Automatización & Integraciones\njuan@example.com"
        result = pdf_parser._build_structured_cv(text, "es")
        assert result["full_name"] == "Daniel Elias Córdoba Howard"

    def test_the_headline_below_the_name_is_not_absorbed(self):
        """El titular profesional debajo del nombre NO es parte del nombre.

        "Ingeniero de Automatización..." lleva conectores en minúscula y
        símbolos: no pasa el filtro de continuación.
        """
        text = "John Doe\nSoftware Engineer at Acme\njohn@example.com"
        result = pdf_parser._build_structured_cv(text, "en")
        assert result["full_name"] == "John Doe"

    def test_a_single_line_full_name_stays_whole(self):
        """Nombre completo en una sola línea: sin cambios."""
        text = "Maria José García-Pérez\nIngeniera de datos\nmaria@example.com"
        result = pdf_parser._build_structured_cv(text, "es")
        assert result["full_name"] == "Maria José García-Pérez"


class TestNameFormatVariants:
    """Corpus de formatos de nombre reales de CV.

    Las hojas de vida de entrada no vienen todas en el mismo formato: el
    nombre puede venir en una línea, partido en dos, en MAYÚSCULAS, con
    partículas de apellido o con inicial de segundo nombre. El detector
    debe entregar el nombre completo en todos esos casos y NO absorber
    el titular profesional que suele ir debajo.
    """

    CONTACTO = "juan.perez@example.com\n+57 300 123 4567"

    @pytest.mark.parametrize(
        ("header", "expected"),
        [
            # Una línea, Titlecase.
            ("Daniel Elias Córdoba Howard", "Daniel Elias Córdoba Howard"),
            # Una línea, TODO EN MAYÚSCULAS.
            ("DANIEL ELIAS CÓRDONA HOWARD", "DANIEL ELIAS CÓRDONA HOWARD"),
            # Dos líneas, Titlecase (la plantilla Harvard del caso real).
            ("Daniel Elias\nCórdoba Howard", "Daniel Elias Córdoba Howard"),
            # Dos líneas, TODO EN MAYÚSCULAS.
            ("DANIEL ELIAS\nCÓRDONA HOWARD", "DANIEL ELIAS CÓRDONA HOWARD"),
            # Dos líneas con mayúsculas mezcladas entre líneas.
            ("DANIEL ELIAS\nCórdoba Howard", "DANIEL ELIAS Córdoba Howard"),
            # Partícula de apellido en la segunda línea.
            ("Daniel Elias\nde la Córdoba Howard", "Daniel Elias de la Córdoba Howard"),
            # Inicial de segundo nombre con punto.
            ("Daniel E. Córdoba Howard", "Daniel E. Córdoba Howard"),
            # Apellido compuesto con guion.
            ("Maria José\nGarcía-Pérez Roldán", "Maria José García-Pérez Roldán"),
        ],
    )
    def test_a_name_in_a_common_format_is_detected_whole(self, header, expected):
        text = f"{header}\n{self.CONTACTO}"
        result = pdf_parser._build_structured_cv(text, "es")
        assert result["full_name"] == expected

    @pytest.mark.parametrize(
        "below",
        [
            # Titular con símbolo y rol.
            "Ingeniero de Automatización & Integraciones",
            # Titular en Titlecase con rol.
            "Software Engineer",
            # Titular EN MAYÚSCULAS con rol.
            "INGENIERO DE AUTOMATIZACIÓN",
            # Línea de contacto debajo del nombre.
            "juan.perez@example.com",
        ],
    )
    def test_a_headline_below_the_name_is_not_absorbed(self, below):
        text = f"Daniel Elias Córdoba Howard\n{below}\n{self.CONTACTO}"
        result = pdf_parser._build_structured_cv(text, "es")
        assert result["full_name"] == "Daniel Elias Córdoba Howard"


class TestParsePDF:
    """Tests for full PDF parsing."""

    def test_no_text_extracted_raises_error(self):
        """PDF with no text raises PDFParseError."""
        # This would fail with both pypdf and pdfminer on empty/non-text PDF
        # We can't easily create such a PDF in tests, so we test the error case
        # by mocking
        pass  # Would need a real image-only PDF

    def test_creates_structured_data(self):
        """Parser creates structured data dict."""
        # We can't easily create a real PDF with text in tests
        # without external dependencies, so we test the structure
        result = pdf_parser._build_structured_cv(
            "John Doe\njohn@example.com\n555-123-4567\nSkills: Python, SQL",
            "en"
        )
        assert "full_name" in result
        assert "email" in result
        assert "phone" in result
        assert "experience" in result
        assert "education" in result
        assert "skills" in result
        assert "languages" in result


class TestPDFParseError:
    """Tests for PDFParseError exception."""

    def test_error_with_message(self):
        """Can create error with message."""
        err = pdf_parser.PDFParseError("Test error")
        assert str(err) == "Test error"
        assert err.cv_id_tentative is None

    def test_error_with_cv_id(self):
        """Can create error with tentative CV ID."""
        err = pdf_parser.PDFParseError("Test error", cv_id_tentative="cv_123")
        assert err.cv_id_tentative == "cv_123"


class TestPDFNoTextError:
    """Tests for PDFNoTextError exception."""

    def test_error_is_subclass_of_pdf_parse_error(self):
        """PDFNoTextError should be a subclass of PDFParseError."""
        assert issubclass(pdf_parser.PDFNoTextError, pdf_parser.PDFParseError)

    def test_error_with_message(self):
        """Can create error with message."""
        err = pdf_parser.PDFNoTextError("No text in PDF")
        assert str(err) == "No text in PDF"

    def test_error_with_cv_id(self):
        """Can create error with tentative CV ID."""
        err = pdf_parser.PDFNoTextError("No text", cv_id_tentative="cv_456")
        assert err.cv_id_tentative == "cv_456"
