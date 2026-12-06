from secondchair.prepset import build_items, parse_enrichment, prompt_for


def test_prompt_numbers_the_questions():
    assert "1. What is a pod?\n2. Why Terraform?" in prompt_for(["What is a pod?", "Why Terraform?"])


def test_enrichment_is_padded_and_survives_garbage():
    assert parse_enrichment("nonsense", 2) == [{}, {}]
    rows = parse_enrichment('text [{"lang": "de", "kind": "technical"}, 5] more', 3)
    assert rows == [{"lang": "de", "kind": "technical"}, {}, {}]


def test_items_have_the_question_set_shape_and_safe_defaults():
    items = build_items("int_0123456789abcdef", ["Was ist ein Pod?", "Tell me about yourself"],
                        [{"lang": "de", "kind": "technical", "topic": "Kubernetes", "keywords": ["Pod"], "expected_points": ["smallest unit"]},
                         {"lang": "xx", "kind": "weird"}])
    assert items[0] == {"id": "pl-01234567-1", "lang": "de", "text": "Was ist ein Pod?", "kind": "technical", "topic": "kubernetes",
                        "spoken_as": "question", "keywords": ["pod"], "expected_points": ["smallest unit"],
                        "interview": "int_0123456789abcdef"}
    assert items[1]["lang"] == "en" and items[1]["kind"] == "technical" and items[1]["keywords"] == []


def test_a_topic_line_is_spoken_as_the_question_the_model_wrote():
    items = build_items("int_0123456789abcdef", ["Git commands, branching", "Why Kubernetes?"],
                        [{"question": "Which Git commands do you use daily, and how do you branch?", "kind": "technical"},
                         {"question": "", "kind": "technical"}])
    assert items[0]["text"] == "Which Git commands do you use daily, and how do you branch?"
    assert items[1]["text"] == "Why Kubernetes?"                       # no usable rewrite: the entry itself is spoken
    assert "question" in prompt_for(["x"])
