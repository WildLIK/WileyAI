"""Play WileyAI/Silero fixtures through Windows speakers, observing an ADB-attached phone.

Keep the phone on its usual microphone route near the speakers. Synthetic mixing
ratios are digital input levels, not measurements at the phone microphone.
"""

from argparse import ArgumentParser
from pathlib import Path
import json
import os
import re
import subprocess
import sys
import time
import wave
import xml.etree.ElementTree as ET


def prepare(output, wiley_data):
    import numpy as np

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from core.voice import Voice

    engine = Voice(wiley_data)
    phrases = {
        "time": "Вайли, который час?",
        "volume": "Вайли, сделай музыку потише.",
        "next": "Вайли, следующий трек.",
        "pause": "Вайли, поставь на паузу.",
        "wake": "Вайли!",
        "question": "Который час?",
        "background": "Сегодня здесь тёплая погода. Завтра в городе откроется выставка. "
                      "На выходных можно гулять в парке или почитать книгу.",
    }
    for name, text in phrases.items():
        voices = ("xenia", "aidar") if name in {"time", "wake", "question"} else ("xenia",)
        for voice in voices:
            (output / f"{name}-{voice}.wav").write_bytes(engine.synthesize(text, voice))

    def read(name):
        with wave.open(str(output / f"{name}.wav"), "rb") as wav:
            if (wav.getframerate(), wav.getsampwidth(), wav.getnchannels()) != (48000, 2, 1):
                raise ValueError("Expected the 48 kHz mono Silero output")
            return np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2").astype(np.float64)

    def write(name, pcm):
        with wave.open(str(output / f"{name}.wav"), "wb") as wav:
            wav.setparams((1, 2, 48000, 0, "NONE", ""))
            wav.writeframes(np.clip(pcm, -32768, 32767).astype("<i2").tobytes())

    command = read("time-xenia")
    speech = read("background-xenia")
    positions = np.arange(len(speech)) / 48000
    pitches = np.array([220, 262, 330, 294, 247, 196, 220, 262])
    note = pitches[(positions * 2).astype(int) % len(pitches)]
    phase = 2 * np.pi * np.cumsum(note) / 48000
    melody = (np.sin(phase) + .25 * np.sin(phase * 2)) * np.exp(-5 * (positions * 2 % 1))
    for kind, background in (("speech", speech), ("instrumental", melody)):
        for db in (6, 0, -6):
            sample = np.zeros(len(background))
            start = 48000
            sample[start:start + len(command)] = command
            window = background[start:start + len(command)]
            ratio = np.sqrt(np.mean(command ** 2) / np.mean(window ** 2)) / (10 ** (db / 20))
            mixed = sample + background * ratio
            write(f"time-{kind}-{db:+d}db", mixed * min(1, 31000 / np.max(np.abs(mixed))))
    write("instrumental-only", melody * 5000)


def run_trials(args):
    import winsound

    def adb(*parts):
        return subprocess.run([args.adb, "-P", str(args.port), "-s", args.serial, *parts],
                              capture_output=True, encoding="utf-8", errors="replace",
                              timeout=12, check=True).stdout

    def play(name):
        winsound.PlaySound(str((args.output / f"{name}.wav").resolve()), winsound.SND_FILENAME)

    def shown():
        return bool(re.search(r"\bmShown=true\b", adb("shell", "dumpsys", "voiceinteraction")))

    def outcome():
        tag = "/data/local/tmp/wiley-r041-probe.xml"
        contents = adb("shell", f"uiautomator dump --compressed {tag} >/dev/null && cat {tag} && rm {tag}")
        match = re.search(r"<hierarchy.*?</hierarchy>", contents, re.S)
        if not match:
            return "ui_unavailable"
        labels = [node.get("text", "") for node in ET.fromstring(match[0]).iter("node")]
        if any(re.search(r"Сейчас\s+\d{1,2}:\d{2}", text) for text in labels):
            return "time_answer"
        if any("Не удалось распознать речь" in text for text in labels):
            return "empty_asr"
        if any("Установите" in text and "модель" in text.lower() for text in labels):
            return "model_requested"
        if any("Слушаю" in text or "Говорите" in text for text in labels):
            return "listening"
        if any("Распознаю" in text for text in labels):
            return "decoding"
        return "other"

    if adb("shell", "getprop", "ro.product.model").strip() != "SM-S916B":
        raise ValueError("Select the physical Galaxy S23+ using --serial")
    if shown():
        raise ValueError("Close the existing assistant session before starting the benchmark")
    for case in args.trial:
        began = time.time()
        if case.startswith("after-owner-"):
            playback = case.removeprefix("after-owner-")
            deadline = time.monotonic() + 40
            while not shown() and time.monotonic() < deadline:
                time.sleep(.15)
            if not shown():
                print(json.dumps({"trial": case, "outcome": "operator_wake_not_observed"}), flush=True)
                continue
            play(playback)
        elif case.startswith("split-"):
            _, speaker, gap = case.split("-")
            play(f"wake-{speaker}")
            time.sleep(float(gap))
            play(f"question-{speaker}")
        else:
            play(case)
        visible = shown()
        deadline = time.monotonic() + 17
        result = "no_window_observed"
        while time.monotonic() < deadline:
            if not visible:
                time.sleep(.2)
                visible = shown()
                if not visible and time.time() - began > 10:
                    break
                continue
            result = outcome()
            if result in {"time_answer", "empty_asr", "model_requested"}:
                break
            time.sleep(.25)
        row = {"trial": case, "started_epoch": began, "wake_window": visible, "outcome": result}
        print(json.dumps(row), flush=True)
        with args.results.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row) + "\n")
        if shown():
            adb("shell", "input", "keyevent", "KEYCODE_BACK")
        time.sleep(4)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--wiley-data", type=Path)
    parser.add_argument("--adb", default=os.path.join(os.environ.get("LOCALAPPDATA", ""), "Android", "Sdk",
                                                      "platform-tools", "adb.exe"))
    parser.add_argument("--port", type=int, default=5037)
    parser.add_argument("--serial")
    parser.add_argument("--results", type=Path)
    parser.add_argument("--trial", action="append", default=[])
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    if args.wiley_data:
        prepare(args.output, args.wiley_data)
    if args.trial:
        if not args.serial or not args.results:
            parser.error("--trial requires --serial and --results")
        run_trials(args)


if __name__ == "__main__":
    main()
