"""Apply night-time speech attenuation to audio, not media-player volume.

The source player level is never changed, so Music Assistant streams are
unaffected and there is no volume state to restore after TTS.
"""
from datetime import datetime, time
from io import BytesIO
import wave
from array import array
import sys


WINDOW = ("23:00", "07:00")
LEVEL = 20  # percent


def quiet_hours(now=None, window=WINDOW):
    """From the window's start to its end, which may cross midnight. The same time twice is never quiet."""
    clock = (now or datetime.now().astimezone()).time()
    start, end = (time.fromisoformat(value) for value in window)
    return start <= clock < end if start <= end else clock >= start or clock < end


def attenuate_wav(audio, *, now=None, window=WINDOW, level=LEVEL):
    """Scale 16-bit PCM speech samples to the quiet hours level (percent)."""
    if not quiet_hours(now, window):
        return audio
    with wave.open(BytesIO(audio), "rb") as source:
        params = source.getparams()
        if params.sampwidth != 2 or params.comptype != "NONE":
            raise ValueError("Quiet speech requires uncompressed 16-bit PCM")
        frames = source.readframes(params.nframes)
    samples = array("h")
    samples.frombytes(frames)
    if sys.byteorder != "little":
        samples.byteswap()
    for index, value in enumerate(samples):
        samples[index] = int(value * level / 100)
    if sys.byteorder != "little":
        samples.byteswap()
    result = BytesIO()
    with wave.open(result, "wb") as output:
        output.setparams(params)
        output.writeframes(samples.tobytes())
    return result.getvalue()
