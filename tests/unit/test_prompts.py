"""Тесты для prompts.py: sanitize, aspect, filename."""

from __future__ import annotations

import dataclasses

import pytest

from imagen.comfyui.prompts import (
    Resolution,
    get_resolution,
    json_escape,
    list_aspects,
    make_filename_prefix,
    parse_output_filename,
    sanitize_prompt,
)


class TestSanitizePrompt:
    def test_empty(self) -> None:
        assert sanitize_prompt("") == ""

    def test_plain_text(self) -> None:
        assert sanitize_prompt("a beautiful sunset") == "a beautiful sunset"

    def test_strips_whitespace(self) -> None:
        assert sanitize_prompt("  hello  ") == "hello"

    def test_removes_null_byte(self) -> None:
        assert sanitize_prompt("hello\x00world") == "helloworld"

    def test_removes_control_chars(self) -> None:
        # \x07 (BEL), \x1b (ESC) должны быть удалены
        assert sanitize_prompt("a\x07b\x1bc") == "abc"

    def test_preserves_newline_tab(self) -> None:
        # \n и \t — допустимы
        assert sanitize_prompt("line1\nline2\tcol") == "line1\nline2\tcol"

    def test_max_length(self) -> None:
        long = "a" * 3000
        out = sanitize_prompt(long, max_length=100)
        assert len(out) == 100

    def test_preserves_unicode(self) -> None:
        # Юникод (русский, эмодзи) сохраняется
        assert sanitize_prompt("красивый закат 🌅") == "красивый закат 🌅"

    def test_preserves_json_special_chars(self) -> None:
        # Эти символы нужны для тестирования последующей JSON-эскейп
        text = 'She said "hello" with backslash \\ and quote \''
        out = sanitize_prompt(text)
        assert out == text


class TestJsonEscape:
    def test_simple(self) -> None:
        assert json_escape("hello") == '"hello"'

    def test_quotes(self) -> None:
        # Кавычки экранируются
        result = json_escape('say "hi"')
        assert result == '"say \\"hi\\""'

    def test_backslash(self) -> None:
        result = json_escape("path\\to\\file")
        assert result == '"path\\\\to\\\\file"'

    def test_newline_in_string(self) -> None:
        result = json_escape("line1\nline2")
        assert result == '"line1\\nline2"'

    def test_unicode_preserved(self) -> None:
        result = json_escape("тест 🌅")
        assert "тест" in result
        assert "🌅" in result


class TestResolution:
    def test_creation(self) -> None:
        r = Resolution(1024, 1024)
        assert r.width == 1024
        assert r.height == 1024

    def test_invalid_size(self) -> None:
        with pytest.raises(ValueError):
            Resolution(0, 1024)
        with pytest.raises(ValueError):
            Resolution(1024, -1)

    def test_must_be_divisible_by_16(self) -> None:
        with pytest.raises(ValueError, match="divisible by 16"):
            Resolution(1023, 1024)
        with pytest.raises(ValueError, match="divisible by 16"):
            Resolution(1024, 1023)

    def test_frozen(self) -> None:
        r = Resolution(1024, 1024)
        with pytest.raises(dataclasses.FrozenInstanceError):
            r.width = 512  # type: ignore[misc]


class TestGetResolution:
    def test_all_aspects(self) -> None:
        for aspect in list_aspects():
            res = get_resolution(aspect)
            assert res.width % 16 == 0
            assert res.height % 16 == 0

    def test_specific_values(self) -> None:
        assert get_resolution("1:1") == Resolution(1024, 1024)
        assert get_resolution("3:4") == Resolution(896, 1152)
        assert get_resolution("4:3") == Resolution(1152, 896)
        assert get_resolution("9:16") == Resolution(768, 1344)
        assert get_resolution("16:9") == Resolution(1344, 768)

    def test_unknown_aspect(self) -> None:
        with pytest.raises(ValueError, match="Unknown aspect"):
            get_resolution("2:1")


class TestFilenamePrefix:
    def test_format(self) -> None:
        prefix = make_filename_prefix(155270571, "a beautiful sunset")
        # imagen/155270571/{ts}_{8-char-hash}
        parts = prefix.split("/")
        assert parts[0] == "imagen"
        assert parts[1] == "155270571"
        # Last part: {timestamp}_{hash}
        last = parts[2]
        assert "_" in last
        hash_part = last.split("_")[-1]
        assert len(hash_part) == 8

    def test_different_prompts_different_hashes(self) -> None:
        p1 = make_filename_prefix(1, "prompt A")
        p2 = make_filename_prefix(1, "prompt B")
        assert p1 != p2

    def test_same_prompt_same_hash(self) -> None:
        p1 = make_filename_prefix(1, "same prompt")
        p2 = make_filename_prefix(1, "same prompt")
        # Хеш должен совпасть (timestamp тоже может совпасть в пределах секунды)
        assert p1.split("_")[-1] == p2.split("_")[-1]


class TestParseOutputFilename:
    def test_basic(self) -> None:
        images = [{"filename": "imagen_001_.png", "subfolder": "", "type": "output"}]
        assert parse_output_filename("imagen", images) == "imagen_001_.png"

    def test_with_subfolder(self) -> None:
        images = [{"filename": "out.png", "subfolder": "imagen/155270571", "type": "output"}]
        assert parse_output_filename("imagen", images) == "imagen/155270571/out.png"

    def test_empty(self) -> None:
        assert parse_output_filename("imagen", []) is None

    def test_picks_first(self) -> None:
        images = [
            {"filename": "first.png", "subfolder": "", "type": "output"},
            {"filename": "second.png", "subfolder": "", "type": "output"},
        ]
        assert parse_output_filename("imagen", images) == "first.png"
