import os
import tempfile
import threading
import wave
from pathlib import Path

_SAMPLE_RATE = 44_100
_BLOCK_SIZE = 1_024
_START_TIMEOUT_S = 10
_STOP_TIMEOUT_S = 5


class VoiceRecorder:
    def __init__(self) -> None:
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._thread: threading.Thread | None = None
        self._path: Path | None = None
        self._error: Exception | None = None

    def start(self) -> None:
        if self._thread is not None:
            raise RuntimeError("This voice recorder has already been started.")

        fd, name = tempfile.mkstemp(prefix="transimage_voice_", suffix=".wav")
        os.close(fd)
        self._path = Path(name)
        self._thread = threading.Thread(target=self._record, daemon=True)
        self._thread.start()
        if not self._ready.wait(_START_TIMEOUT_S):
            self._stop.set()
            self._thread.join(_STOP_TIMEOUT_S)
            self._remove_recording()
            raise RuntimeError("Timed out while starting microphone recording.")
        if self._error is not None:
            error = self._error
            self._remove_recording()
            raise RuntimeError(f"Could not start microphone recording: {error}") from error

    def stop(self) -> Path:
        if self._thread is None or self._path is None:
            raise RuntimeError("Microphone recording has not been started.")

        self._stop.set()
        self._thread.join(_STOP_TIMEOUT_S)
        if self._thread.is_alive():
            raise RuntimeError("Microphone recording did not stop.")
        if self._error is not None:
            error = self._error
            self._remove_recording()
            raise RuntimeError(f"Microphone recording failed: {error}") from error
        if self._path.stat().st_size <= 44:
            self._remove_recording()
            raise RuntimeError("No voice audio was recorded.")
        return self._path

    def _record(self) -> None:
        try:
            import sounddevice as sd

            if self._path is None:
                raise RuntimeError("Recording output file is unavailable.")
            with wave.open(str(self._path), "wb") as output:
                output.setnchannels(1)
                output.setsampwidth(2)
                output.setframerate(_SAMPLE_RATE)
                with sd.RawInputStream(
                    samplerate=_SAMPLE_RATE,
                    channels=1,
                    dtype="int16",
                    blocksize=_BLOCK_SIZE,
                ) as stream:
                    self._ready.set()
                    while not self._stop.is_set():
                        frames, _overflowed = stream.read(_BLOCK_SIZE)
                        output.writeframes(frames)
        except Exception as exc:
            self._error = exc
            self._ready.set()

    def _remove_recording(self) -> None:
        if self._path is not None:
            self._path.unlink(missing_ok=True)
