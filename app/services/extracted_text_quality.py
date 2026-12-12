"""Conservative character-integrity gate, not a semantic readability score."""
import unicodedata


class ExtractedTextQualityError(ValueError):
    def __init__(self) -> None:
        super().__init__("invalid_extracted_text")


def has_invalid_text_characters(text: str) -> bool:
    """Reject non-layout controls/surrogates before normalization can erase them.

    Keep Unicode scripts, combining marks, math/private-use glyphs and format
    characters. This cannot prove correct PDF font mapping or readable prose.
    """
    return any(
        unicodedata.category(char) in {"Cc", "Cs"} and char not in "\t\n\v\f\r\u0085"
        for char in text
    )


def validate_extracted_text(text: str) -> None:
    if has_invalid_text_characters(text):
        raise ExtractedTextQualityError()
