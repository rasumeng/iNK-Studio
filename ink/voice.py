"""The author's own reading of a reel: cleaned up, then each word of the text matched to when it is said.

Parakeet (onnx-asr, optional: `pip install -e .[voice]`) listens on this computer. Without it the words are spread
over the recording, which is close enough for a steady reader. What it hears only sets times, never the text.
"""

import re
import subprocess
from difflib import SequenceMatcher
from pathlib import Path

from ink.reel import find_ffmpeg

RATE = 16000
MAX_BYTES = 40_000_000
MODEL = "nemo-parakeet-tdt-0.6b-v3"
FORMATS = "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,ogg,wav,mp3,aac,flac,caf"
GOOD_MATCH = 0.5  # below this the recording probably reads something else


def save(data, path):
    """Any recording a phone or laptop makes, as a plain WAV with the silence at both ends and all metadata removed."""
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    raw = path.with_name(path.name + ".in")
    raw.write_bytes(data)
    trim = "silenceremove=start_periods=1:start_silence=0.3:start_threshold=-45dB"
    try:
        # Only real recordings: a crafted playlist must not make ffmpeg open other files.
        done = subprocess.run([find_ffmpeg(), "-v", "error", "-y", "-format_whitelist", FORMATS,
                               "-protocol_whitelist", "file", "-i", str(raw),
                               "-map", "0:a:0", "-af", f"{trim},areverse,{trim},areverse", "-t", "300", "-ac", "1",
                               "-ar", "48000", "-c:a", "pcm_s16le", "-map_metadata", "-1", "-fflags", "+bitexact",
                               "-f", "wav", str(tmp)], capture_output=True)
        if done.returncode or not tmp.is_file() or tmp.stat().st_size < 48000:  # under half a second
            raise ValueError("there is no speech in that recording: try again a little louder")
        tmp.replace(path)
    finally:
        raw.unlink(missing_ok=True)
        tmp.unlink(missing_ok=True)


def seconds(path):
    return (Path(path).stat().st_size - 44) / (48000 * 2)


def _plain(word):
    return re.sub(r"[^\w]", "", word.lower())


def load_model():
    """The speech model, or None when it is missing."""
    try:
        import onnx_asr
    except ImportError:
        return None
    try:
        return onnx_asr.load_model(MODEL, quantization="int8").with_timestamps()
    except Exception as e:  # the first use downloads it, which needs the internet
        print(f"the speech model did not load, so the words are spread evenly: {e}")
        return None


def listen(path, model=None):
    """[(word, start)] heard in the recording, or None when the speech model is missing."""
    model = model or load_model()
    if model is None:
        return None
    import numpy as np
    raw = subprocess.run([find_ffmpeg(), "-v", "error", "-i", str(path), "-ar", str(RATE), "-ac", "1", "-f", "f32le", "-"],
                         check=True, capture_output=True).stdout
    sound = np.frombuffer(raw, dtype="float32")
    heard, begin = [], 0
    while begin < len(sound):  # the model wants short pieces, so cut at the quietest moment between 15 and 25 seconds
        end = len(sound)
        if end - begin > 25 * RATE:
            span = sound[begin + 15 * RATE:begin + 25 * RATE]
            block = RATE // 10
            loud = np.abs(span[:len(span) // block * block]).reshape(-1, block).mean(axis=1)
            end = begin + 15 * RATE + int(loud.argmin()) * block + block // 2
        result = model.recognize(sound[begin:end], sample_rate=RATE)
        for token, at in zip(result.tokens or [], result.timestamps or []):
            if token[:1] in (" ", "▁") or not heard:
                heard.append([token.strip(" ▁"), begin / RATE + float(at)])
            else:
                heard[-1][0] += token
        begin = end
    return [(w, at) for w, at in heard if _plain(w)]


def match(texts, heard, length):
    """{"starts": word starts per line, "seconds", "matched": how much of the text was heard, 0 to 1, or None}."""
    words = [w for text in texts for w in text.split()]
    spots = [None] * len(words)
    if heard:
        same = SequenceMatcher(None, [_plain(w) for w in words], [_plain(w) for w, _ in heard], autojunk=False)
        for block in same.get_matching_blocks():
            for k in range(block.size):
                spots[block.a + k] = heard[block.b + k][1]
    found = sum(s is not None for s in spots)
    # Words that were not recognised go between their neighbours, longer words taking longer.
    known = [(-1, 0.0)] + [(i, s) for i, s in enumerate(spots) if s is not None] + [(len(words), max(length - 0.3, 0.1))]
    for (a, start), (b, end) in zip(known, known[1:]):
        gap = words[max(a, 0):b]
        if b - a < 2:
            continue
        sizes = [len(w) + 2 for w in gap]
        run = 0
        for k, size in enumerate(sizes):
            i = max(a, 0) + k
            if spots[i] is None:
                spots[i] = start + (end - start) * run / sum(sizes)
            run += size
    last, starts, n = 0.0, [], 0
    for text in texts:
        line = []
        for _ in text.split():
            last = max(last, spots[n])
            line.append(round(last, 3))
            n += 1
        starts.append(line)
    return {"starts": starts, "seconds": round(length, 3),
            "matched": round(found / len(words), 2) if heard is not None and words else None}
