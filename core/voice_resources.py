"""Release resident speech models on idle; never loads models or calls providers."""
import asyncio
import logging
import psutil


GIB = 1024**3


def idle_seconds(settings):
    policy = settings.voice_idle_timeout
    if policy == "never":
        return None
    if policy == "profile":
        return {"eco": 60, "balanced": 300, "quality": 900}[settings.profile]
    return {"1m": 60, "5m": 300, "15m": 900}[policy]


def pressure(sample):
    if sample.available < max(GIB, sample.total * .08):
        return "critical"
    if sample.available < max(2 * GIB, sample.total * .15):
        return "limited"
    return "normal"


def adaptive_timeout(settings, sample, *, reused):
    timeout = idle_seconds(settings)
    if settings.voice_idle_timeout != "profile":
        return timeout
    if not reused:
        timeout = min(timeout, {"eco": 60, "balanced": 180, "quality": 480}[settings.profile])
    limit = {"critical": 30, "limited": 90}.get(pressure(sample))
    return min(timeout, limit) if limit is not None else timeout


def prepare_tts(settings, engine, sample):
    if engine in {"sapi", "cloud"}:
        return engine
    return engine if settings.profile != "eco" and pressure(sample) == "normal" else ""


async def release_idle(store, voice, *, memory=psutil.virtual_memory):
    if not (voice.models or voice.tts_model is not None or voice.piper.model is not None):
        return []
    config = await asyncio.to_thread(store.settings)
    timeout = idle_seconds(config)
    if timeout is None:
        return []
    sample = memory() if config.voice_idle_timeout == "profile" else None
    def timeout_for(key):
        return adaptive_timeout(config, sample, reused=voice.reused_recently(key)) if sample is not None else timeout
    released = await voice.unload(idle_seconds=timeout_for)
    if released:
        await asyncio.to_thread(store.audit, "voice.idle_unload", ", ".join(released), "unloaded")
    return released


async def run_idle_resources(store, voice, *, interval=15):
    while True:
        await asyncio.sleep(interval)
        try:
            await release_idle(store, voice)
        except Exception:
            logging.getLogger(__name__).exception("Cannot release idle speech models")
