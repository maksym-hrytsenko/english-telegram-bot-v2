from core.vocab.study_modes import STUDY_MODES, get_mode


def test_final_mode_set():
    # v1.1: "write_text" added - a link to the writing section with the pack's words
    assert [m.key for m in STUDY_MODES] == ["cards", "match", "translate", "fill_blank", "write_text"]


def test_keys_are_unique_and_callback_safe():
    keys = [m.key for m in STUDY_MODES]
    assert len(keys) == len(set(keys))
    for mode in STUDY_MODES:
        variant_keys = [v.key for v in mode.variants]
        assert len(variant_keys) == len(set(variant_keys))
        # used inside "v:mode:<mode>:<variant>" callback data - no ":" allowed
        for key in [mode.key, *variant_keys]:
            assert key.replace("_", "").isalnum()


def test_only_cards_and_fill_blank_fork():
    assert [v.key for v in get_mode("cards").variants] == ["en_uk", "uk_en"]
    assert [v.key for v in get_mode("fill_blank").variants] == ["choice", "write"]
    assert get_mode("match").variants == ()
    assert get_mode("translate").variants == ()


def test_get_mode_and_get_variant():
    assert get_mode("cards").label.endswith("Картки")
    assert get_mode("nope") is None
    assert get_mode("cards").get_variant("uk_en").key == "uk_en"
    assert get_mode("cards").get_variant("nope") is None


def test_menu_labels_never_lead_to_different_actions():
    """navigation_action resolves a tapped label across ALL menus, so one
    label must never mean two different things. The same label with the same
    action in several menus (the shared "back to main menu" button) is fine."""
    from interfaces.telegram import menu

    seen: dict[str, tuple[str, str]] = {}
    for key, m in menu._MENUS.items():
        for label, action in m.labels.items():
            if label in seen:
                other_key, other_action = seen[label]
                assert action == other_action, (
                    f"{label!r} means {other_action!r} in {other_key} but {action!r} in {key}"
                )
            seen[label] = (key, action)
