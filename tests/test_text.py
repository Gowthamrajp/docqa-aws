import pytest

from app.text import contains, numbers, plain


@pytest.mark.parametrize(
    ("text", "cut"),
    [
        ("up to 1,50,000 rupees for each delivery", "50,000 rupees for each delivery"),
        ("0.5 percent of the sum insured", "5 percent of the sum insured"),
        ("a share of 1.25 percent", "25 percent"),
        ("version 10.0.19 or later", "version 10.0"),
    ],
)
def test_the_end_or_start_of_a_number_is_not_the_number(text: str, cut: str) -> None:
    assert not contains(text, cut)


def test_punctuation_around_words_and_after_numbers_still_does_not_matter() -> None:
    assert contains("|Gold|500000|13800|", "Gold 500000 13800")
    assert contains("It ends on day 30. Then, a fee applies.", "day 30 then a fee")
    assert plain("A (b), c-d:\n e_f.") == "a b c d e f"


@pytest.mark.parametrize(
    ("answer", "found"),
    [
        ("You have sixty days.", {"60"}),
        ("within twenty-four hours", {"24"}),
        ("after two years, up to 3,00,000 rupees", {"2", "300000"}),
        ("The two plans share ten of them.", set()),  # ordinary English, not a figure
        ("one of the sections", set()),
    ],
)
def test_number_words_count_when_they_measure_something(answer: str, found: set[str]) -> None:
    assert numbers(answer) == found


def test_the_text_an_answer_is_compared_with_is_read_generously() -> None:
    assert numbers("two to three weeks", loose=True) == {"2", "3"}
