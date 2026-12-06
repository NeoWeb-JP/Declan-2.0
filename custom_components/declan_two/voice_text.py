"""Pronunciation-only adaptation; written names and entity IDs remain unchanged."""
import re

# Written name -> how the voice should say it. Only whole words, any case.
SAY_AS = (
    (re.compile(r"(?<![\w.])Edd\b", re.IGNORECASE), "Ed"),
    (re.compile(r"(?<![\w.])Jaco\b", re.IGNORECASE), "Yahko"),  # Afrikaans: "Yah-ko", not "Jacko"
)


def spoken_text(text):
    for written, said in SAY_AS:
        text = written.sub(said, text)
    return text
