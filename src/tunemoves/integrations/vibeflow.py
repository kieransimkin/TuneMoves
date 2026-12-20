"""Publish completed audio to the existing VibeFlow tray without changing job results."""
from __future__ import annotations

from contextlib import contextmanager
import logging
from pathlib import Path
import wave

log = logging.getLogger(__name__)


@contextmanager
def producer(*, desktop: bool):
    """Start the producer even without a subscriber; only desktop may launch the tray."""
    service = None
    try:
        from danceflow_vibeflow.moves import MovesService

        service = MovesService(producer="TuneMoves")
        service.start()
    except ImportError:
        log.debug("Install the TuneMoves vibeflow extra for local notifications.")
    except Exception as exc:
        log.warning("VibeFlow producer unavailable (%s)", type(exc).__name__)

    try:
        if service is not None and not service.started:
            yield None
            return
        if service is not None and desktop:
            try:
                from danceflow_vibeflow.moves_supervisor import TrayMonitor

                service.tray_monitor = TrayMonitor(service.directory).start()
            except Exception as exc:
                log.warning("VibeFlow tray supervision unavailable (%s)", type(exc).__name__)
        yield service
    finally:
        if service is not None:
            try:
                service.close()
            except Exception as exc:
                log.warning("VibeFlow producer cleanup failed (%s)", type(exc).__name__)


def publish_audio(service, path, *, frames, sample_rate, channels, kind, name=None,
                  cancelled=None, wav_encoding=None) -> bool:
    """Read every sample frame before offering the file to the asset receiver."""
    try:
        if service is None or (cancelled is not None and cancelled()):
            return False
        # Discovery polls the registry. Give fast jobs a bounded rendezvous.
        if not service.asset_interested.wait(timeout=1.5):
            return False
        path = Path(path)
        if path.is_symlink() or not path.is_file() or path.suffix.lower() != ".wav":
            return False
        before = path.stat()
        if wav_encoding is not None:
            from tunemoves.render.project import _cancel
            from tunemoves.render.stereo_wav import verify_stereo

            if channels != 2:
                return False
            verify_stereo(path, wav_encoding, sample_rate, frames, lambda: _cancel(cancelled))
        else:
            with wave.open(str(path), "rb") as audio:
                if frames <= 0 or (audio.getnframes(), audio.getframerate(),
                                   audio.getnchannels()) != (frames, sample_rate, channels):
                    return False
                stride = channels * audio.getsampwidth()
                remaining = frames
                while remaining:
                    if cancelled is not None and cancelled():
                        return False
                    count = min(remaining, 65536)
                    if len(audio.readframes(count)) != count * stride:
                        return False
                    remaining -= count
        after = path.stat()
        if (before.st_size, before.st_mtime_ns, before.st_ino) != (
            after.st_size, after.st_mtime_ns, after.st_ino
        ) or (cancelled is not None and cancelled()):
            return False
        return service.publish_file(path, kind=kind, stage="final", name=name)
    except Exception as exc:
        log.debug("VibeFlow audio delivery skipped (%s)", type(exc).__name__)
        return False


def run_render(render, *args, desktop: bool, cancelled=None, **kwargs):
    if cancelled is not None:
        kwargs["cancelled"] = cancelled
    with producer(desktop=desktop) as service:
        result = render(*args, **kwargs)
        publish_audio(service, result.path, frames=result.frames, sample_rate=result.sample_rate,
                      channels=result.channels, kind="audio-render", cancelled=cancelled,
                      wav_encoding=getattr(result, "wav_encoding", None))
        return result


def publish_take(service, take, path, *, cancelled=None):
    asset = take.asset
    name = f"{take.label[:240]}.wav"
    return publish_audio(service, path, frames=asset.frames, sample_rate=asset.sample_rate,
                         channels=asset.channels, kind="generated-audio", name=name,
                         cancelled=cancelled)


def run_take(generate, *args, **kwargs):
    from tunemoves.core.takes import inspect_take

    with producer(desktop=False) as service:
        result = generate(*args, **kwargs)
        if service is not None:
            try:
                receipt = Path(result["receipt_path"])
                publish_take(service, inspect_take(receipt), receipt.with_name("take.wav"))
            except Exception as exc:
                log.debug("VibeFlow take verification skipped (%s)", type(exc).__name__)
        return result
