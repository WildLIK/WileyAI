import pytest
from pydantic import ValidationError

from core.config import Settings
from core.persona import prompt
from core.storage import Store


@pytest.mark.parametrize("mode", ["text", "conversation"])
def test_legacy_settings_keep_the_standard_style(mode):
    settings = Settings.model_validate({"personality": "Тестовый характер."})

    assert settings.response_style == "default"
    assert "Стиль ответа по умолчанию" not in prompt(settings, mode)


@pytest.mark.parametrize(("style", "text_hint", "voice_hint"), [
    ("concise", "короткий вывод", "короткий вывод"),
    ("stepwise", "нумерованных шагах", "назови шаги словами"),
    ("detailed", "причины и существенные оговорки", "пояснения короткими фразами"),
])
def test_style_respects_mode_and_explicit_request(style, text_hint, voice_hint):
    settings = Settings(response_style=style, personality="Тестовый характер.")
    text = prompt(settings)
    voice = prompt(settings, "conversation")

    assert text_hint in text
    assert voice_hint in voice
    assert "Явная просьба о формате или объёме важнее" in text
    assert "Явная просьба о формате или объёме важнее" in voice
    assert "Тестовый характер." in text and "Тестовый характер." in voice
    assert "Без backend Pending не предлагай подтверждать инструмент" in text
    assert "Без backend Pending не предлагай подтверждать инструмент" in voice


def test_choice_is_persisted_and_limited_to_known_values(tmp_path):
    path = tmp_path / "wiley.sqlite3"
    Store(path).save_settings(Settings(response_style="stepwise"))

    assert Store(path).settings().response_style == "stepwise"
    with pytest.raises(ValidationError):
        Settings(response_style="attempt to smuggle arbitrary instructions")
