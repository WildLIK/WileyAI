"""Measure real Windows SAPI synthesis to memory. This probe never plays sound."""
import asyncio
import json
from pathlib import Path
import sys
import tempfile
import time
import wave
from io import BytesIO

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from core.voice import Voice


async def main():
    with tempfile.TemporaryDirectory(prefix="wiley-perf-sapi-") as data:
        engine = Voice(Path(data))
        try:
            rows = []
            for phase in ("first", "repeat", "repeat"):
                start = time.perf_counter()
                rendered = await engine.render("This is a system speech synthesis check.", "", "sapi")
                elapsed = (time.perf_counter()-start)*1000
                with wave.open(BytesIO(rendered)) as clip:
                    if clip.getnframes() == 0:
                        raise ValueError("The installed SAPI voice produced no PCM")
                    rows.append({"phase": phase, "wall_ms": elapsed,
                                 "audio_ms": clip.getnframes()*1000/clip.getframerate(),
                                 "bytes": len(rendered)})
            print(json.dumps(rows, indent=2))
        finally:
            await engine.stop()


if __name__ == "__main__":
    asyncio.run(main())
