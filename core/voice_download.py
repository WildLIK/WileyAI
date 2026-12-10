"""Run the existing weight installers in a cancellable child process."""
from pathlib import Path
import json
import sys

import httpx

from .voice import Voice


def download(voice, model, progress=None, telemetry=None):
    if model == "qwen3-tts-0.6b":
        return voice.qwen.download()
    if model in {"silero-v5-ru", "silero-v5.6-ru"}:
        version = "v5_ru" if model == "silero-v5-ru" else "v5_6_ru"
        if telemetry:
            return voice.download_tts(version, telemetry=telemetry)
        return voice.download_tts(version, progress) if progress else voice.download_tts(version)
    if model.startswith("piper-"):
        return voice.piper.download(model.removeprefix("piper-"))
    if model not in {"tiny", "base", "small", "gigaam-v3"}:
        raise ValueError("Неподдерживаемая голосовая модель")
    if telemetry and model == "gigaam-v3":
        return voice.download(model, telemetry=telemetry)
    return voice.download(model)


if __name__ == "__main__":
    try:
        def telemetry(stage, completed, total, file, source):
            print("WILEY_TRANSFER", json.dumps(dict(phase=stage, completed=completed,
                  total=total, file=file, source=source)), flush=True)
        download(Voice(Path(sys.argv[1])), sys.argv[2], telemetry=telemetry)
    except (httpx.HTTPError, OSError, ValueError) as error:
        if isinstance(error, httpx.HTTPError):
            reason = "network"
        elif isinstance(error, OSError):
            reason = "disk"
        elif any(part in str(error).lower() for part in ("контрольная сумма", "отсутствуют файлы", "sha-256")):
            reason = "integrity"
        else:
            reason = "engine"
        print("WILEY_ERROR", reason, flush=True)
        raise SystemExit(1) from None
