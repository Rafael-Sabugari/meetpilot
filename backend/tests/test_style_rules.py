from app.ai import copilot


def test_style_rules_live_in_their_own_file_and_get_the_tone() -> None:
    assert copilot.STYLE_RULES.count("{tone}") == 1
    rules = copilot.instructions("pt-BR", "formal")
    assert "2. The answer is the exact words the User can say aloud" in rules
    assert "{tone}" not in rules and copilot.TONES["formal"] in rules


def test_tuned_rules_can_be_tried_without_touching_the_file() -> None:
    old = copilot.STYLE_RULES
    try:
        copilot.STYLE_RULES = "Talk like a friend. Tone: {tone}."
        assert "2. Talk like a friend. Tone:" in copilot.instructions("pt-BR", "natural")
    finally:
        copilot.STYLE_RULES = old
