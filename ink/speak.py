"""A computer voice that reads a generated reel, made on this computer with Pocket TTS (optional, `[voice]` install)."""

import io
import re
import wave
from importlib.util import find_spec

from ink import voice

# Picked by the author. `paid` is False where the voice's own licence is non-commercial (CC BY-NC); the rest are CC BY.
VOICES = {"eponine": {"name": "Eponine", "paid": True}, "azelma": {"name": "Azelma", "paid": True},
          "fantine": {"name": "Fantine", "paid": True}, "jean": {"name": "Jean", "paid": False}}
PAUSE = 0.45  # seconds between lines


def installed():
    return find_spec("pocket_tts") is not None


def read(texts, who, path):
    """Read the lines one by one into `path`, the same kind of file a recording becomes."""
    import numpy as np
    from pocket_tts import TTSModel

    model = TTSModel.load_model()  # the first use downloads it, which needs the internet
    state = model.get_state_for_audio_prompt(who)
    pause = np.zeros(int(PAUSE * model.sample_rate), dtype="float32")
    parts = []
    for text in texts:
        if re.search(r"\w", text):  # a line of only marks has nothing to say
            parts.append(model.generate_audio(state, " ".join(text.split())).numpy())
        parts.append(pause)
    sound = (np.clip(np.concatenate(parts), -1, 1) * 32767).astype("<i2")
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(model.sample_rate)
        w.writeframes(sound.tobytes())
    voice.save(out.getvalue(), path)
