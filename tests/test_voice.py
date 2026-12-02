import sys
import time
import wave
from types import SimpleNamespace

import pytest

from transimage.voice import VoiceRecorder


class _InputStream:
    def __init__(self, **_kwargs) -> None:
        pass

    def __enter__(self):
        return self

    def __exit__(self, *_args) -> None:
        return None

    def read(self, size: int):
        time.sleep(0.005)
        return b"\x01\x00" * size, False


def test_recording_produces_a_wav_file(monkeypatch) -> None:
    monkeypatch.setitem(
        sys.modules,
        "sounddevice",
        SimpleNamespace(RawInputStream=_InputStream),
    )
    recorder = VoiceRecorder()
    recorder.start()
    time.sleep(0.02)
    path = recorder.stop()

    try:
        with wave.open(str(path), "rb") as audio:
            assert audio.getnchannels() == 1
            assert audio.getsampwidth() == 2
            assert audio.getframerate() == 44_100
            assert audio.getnframes() > 0
    finally:
        path.unlink(missing_ok=True)


def test_microphone_start_failure_is_reported(monkeypatch) -> None:
    class _UnavailableInput:
        def __init__(self, **_kwargs) -> None:
            raise RuntimeError("no microphone")

    monkeypatch.setitem(
        sys.modules,
        "sounddevice",
        SimpleNamespace(RawInputStream=_UnavailableInput),
    )
    recorder = VoiceRecorder()

    with pytest.raises(RuntimeError, match="no microphone"):
        recorder.start()
