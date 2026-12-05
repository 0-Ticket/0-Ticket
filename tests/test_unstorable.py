from __future__ import annotations

import pytest

from soc.normalize.errors import NormalizeError


def test_shared_helpers_keep_the_normalizer_import_compatibility_aliases() -> None:
    from soc.normalize.run import EscapeCollisionError as LegacyEscapeCollisionError
    from soc.normalize.run import escape_unstorable as legacy_escape_unstorable
    from soc.unstorable import (
        EscapeCollisionError,
        escape_unstorable,
        escape_unstorable_text,
        escape_unstorable_values,
    )

    assert LegacyEscapeCollisionError is EscapeCollisionError
    assert legacy_escape_unstorable is escape_unstorable
    assert escape_unstorable_text("synthetic\x00" + chr(0xD800)) == r"synthetic\u0000\ud800"
    assert escape_unstorable_values({"key": "synthetic\x00"}) == {"key": r"synthetic\u0000"}


def test_values_only_escape_recurses_without_changing_dictionary_keys() -> None:
    from soc.unstorable import escape_unstorable_values

    key = "synthetic\x00key"
    value = {key: [{"nested": "synthetic" + chr(0xDFFF)}]}

    escaped = escape_unstorable_values(value)

    assert list(escaped) == [key]
    assert escaped[key] == [{"nested": r"synthetic\udfff"}]
    assert value[key] == [{"nested": "synthetic" + chr(0xDFFF)}]


def test_whole_structure_escaping_preserves_collision_failure_semantics() -> None:
    from soc.unstorable import EscapeCollisionError, escape_unstorable

    with pytest.raises(EscapeCollisionError) as error:
        escape_unstorable({"key\x00": "first", "key\\u0000": "second"})

    assert isinstance(error.value, NormalizeError)
    assert error.value.code == "escape_collision"
