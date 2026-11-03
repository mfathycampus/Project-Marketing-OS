"""Sound effects for videos: a soft whoosh on every cut, a light pop when the text lands, a chime on the closing
card, and a click where the pointer clicks. Synthesised here (no sound files to license or ship), mixed under the
music. Short-form video without them feels flat; with them every cut lands.
"""
import array
import io
import math
import random
import wave

RATE = 44100


def _whoosh(seconds: float = 0.45, seed: int = 1) -> list[float]:
    """Filtered noise that swells and fades: air moving past."""
    rnd = random.Random(seed)
    n = int(seconds * RATE)
    out, lp, lp2 = [], 0.0, 0.0
    for i in range(n):
        x = i / n
        env = math.sin(math.pi * x) ** 1.6
        k = 0.02 + 0.22 * x  # the filter opens as it passes: pitch rises
        lp += k * (rnd.uniform(-1, 1) - lp)
        lp2 += k * (lp - lp2)
        out.append(lp2 * env * 2.2)
    return out


def _pop(seconds: float = 0.11) -> list[float]:
    n = int(seconds * RATE)
    out, ph = [], 0.0
    for i in range(n):
        x = i / n
        f = 950 - 450 * x
        ph += 2 * math.pi * f / RATE
        out.append(math.sin(ph) * math.exp(-x * 7) * 0.55)
    return out


def _click(seconds: float = 0.035, seed: int = 3) -> list[float]:
    rnd = random.Random(seed)
    n = int(seconds * RATE)
    prev, out = 0.0, []
    for i in range(n):
        v = rnd.uniform(-1, 1)
        out.append((v - prev) * math.exp(-i / n * 9) * 0.5)  # high-passed burst: a dry tick
        prev = v
    return out


def _chime(seconds: float = 0.9) -> list[float]:
    n = int(seconds * RATE)
    out = []
    for i in range(n):
        t = i / RATE
        env = math.exp(-t * 4.2) * min(1.0, t * 200)
        out.append((math.sin(2 * math.pi * 880 * t) * 0.5 + math.sin(2 * math.pi * 1320 * t) * 0.3
                    + math.sin(2 * math.pi * 1760 * t) * 0.12) * env * 0.55)
    return out


SOUNDS = {"whoosh": _whoosh, "pop": _pop, "click": _click, "chime": _chime}


def track(events: list[tuple[float, str]], total: float, gain: float = 0.7) -> bytes:
    """A stereo WAV `total` seconds long with each (second, sound) event placed in it."""
    n = int(total * RATE) + 1
    buf = [0.0] * n
    cache: dict[str, list[float]] = {}
    for at, name in events:
        if name not in SOUNDS or at < 0 or at >= total:
            continue
        snd = cache.setdefault(name, SOUNDS[name]())
        start = int(at * RATE)
        for i, v in enumerate(snd[: n - start]):
            buf[start + i] += v
    pcm = array.array("h", (max(-32767, min(32767, int(v * gain * 32767))) for v in buf for _ in (0, 1)))
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(pcm.tobytes())
    return out.getvalue()


def events_for(starts: list[float], cta_index: int | None, clicks: list[float] = (), text_delay: float = 0.18):
    """Cuts get a whoosh (just before the cut), every scene's text a pop, the closing card a chime."""
    ev: list[tuple[float, str]] = []
    for i, s in enumerate(starts):
        if i > 0:
            ev.append((max(0.0, s - 0.22), "whoosh"))
        ev.append((s + (0.05 if i == 0 else text_delay), "chime" if i == cta_index else "pop"))
    ev += [(c, "click") for c in clicks]
    return ev
