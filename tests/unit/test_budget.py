import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from secondchair.answer.budget import allowance, enforce, limits, truncate_words, violations, word_count
from secondchair.types import Answer


def words(n: int, prefix: str = "w") -> str:
    return " ".join(f"{prefix}{i}" for i in range(1, n + 1))


def test_english_limits_match_the_readability_budget():
    lim = limits("en")
    assert lim == {"headline": 12, "bullets": 3, "bullet": 12, "approach": 5,
                   "approach_step": 14, "detail": 60}


def test_german_and_italian_get_the_longer_allowance():
    assert allowance(12, "de") == 15
    assert allowance(8, "it") == 10
    assert limits("de")["detail"] == 78
    assert limits("it") == limits("de")


def test_headline_truncated_at_word_boundary_with_ellipsis():
    answer = Answer(headline=words(13))
    out = enforce(answer, "en")
    assert out.headline == words(12) + "…"


def test_headline_within_budget_is_untouched():
    answer = Answer(headline=words(12))
    assert enforce(answer, "en").headline == words(12)


def test_german_headline_gets_the_allowance_not_the_english_limit():
    out = enforce(Answer(headline=words(16)), "de")
    assert word_count(out.headline) == 15
    assert out.headline.endswith("…")
    assert enforce(Answer(headline=words(15)), "de").headline == words(15)


def test_extra_bullets_and_approach_steps_are_dropped_from_the_end_in_order():
    answer = Answer(bullets=["**A:** one", "**B:** two", "**C:** three", "**D:** four"],
                    approach=[words(3, "s"), words(3, "t"), words(3, "u"), words(3, "v"),
                              words(3, "x"), words(3, "y")])
    out = enforce(answer, "en")
    assert out.bullets == ["**A:** one", "**B:** two", "**C:** three"]
    assert out.approach == [words(3, "s"), words(3, "t"), words(3, "u"), words(3, "v"), words(3, "x")]


def test_bullet_truncation_keeps_bold_key_term_and_closes_the_span():
    bullet = "**Events:** a b c d e f g h i j"
    out = truncate_words(bullet, 8)
    assert out == "**Events:** a b c d e f g…"
    assert out.count("**") % 2 == 0
    assert word_count(out) <= 8


def test_enforce_does_not_mutate_the_input():
    answer = Answer(headline=words(20), detail=words(80))
    enforce(answer, "en")
    assert answer.headline == words(20)
    assert answer.detail == words(80)


def test_violations_empty_after_enforce():
    answer = Answer(headline=words(20), bullets=[words(12)] * 5, approach=[words(14)] * 7,
                    detail=words(90))
    assert violations(answer, "en")
    assert violations(enforce(answer, "en"), "en") == []


def test_violations_name_each_field():
    answer = Answer(headline=words(13), bullets=[words(13)], detail=words(61))
    problems = violations(answer, "en")
    assert any(p.startswith("headline") for p in problems)
    assert any(p.startswith("bullet 1") for p in problems)
    assert any(p.startswith("detail") for p in problems)
    assert violations(Answer(headline=words(12), detail=words(60)), "en") == []
