"""Speak lines in the owner's voice with SILMA TTS (Apache-2.0, open source), on CPU.

Runs in its own Python environment (deploy/setup-voice-clone.sh), never imported by the app: the app writes a job
as JSON on stdin and reads one JSON line per finished line on stdout.

    {"ref": "/path/ref.wav", "ref_text": "exact words of ref", "ckpt": "/path/model_mine.pt" | "",
     "pronunciations": {"جرب": "جَرِّبْ"}, "lines": [{"text": "...", "out": "/path/out.wav"}], "steps": 32,
     "rate": 11.7}

`rate` is the owner's own speaking pace (letters per second, measured from his recordings): every line is sized
to it (speed_for), instead of SILMA's estimate, which made generated lines a third slower than he speaks.

A fine-tuned checkpoint (trained on the owner's recordings, tools/train_my_voice.ipynb) replaces the base
weights; without one, the voice is cloned from the reference clip alone.
"""
import json
import re
import sys
import time

DIACRITICS = re.compile(r"[ً-ْٰ]")
TASHKEEL = re.compile(r"[\u064B-\u0652]")  # what SILMA counts as diacritics (infer_process)

ONES = ["صفر", "واحد", "اثنين", "ثلاثة", "أربعة", "خمسة", "ستة", "سبعة", "ثمانية", "تسعة", "عشرة", "أحد عشر",
        "اثنا عشر", "ثلاثة عشر", "أربعة عشر", "خمسة عشر", "ستة عشر", "سبعة عشر", "ثمانية عشر", "تسعة عشر"]
TENS = ["", "", "عشرين", "ثلاثين", "أربعين", "خمسين", "ستين", "سبعين", "ثمانين", "تسعين"]
HUNDREDS = ["", "مية", "ميتين", "ثلاثمية", "أربعمية", "خمسمية", "ستمية", "سبعمية", "ثمانمية", "تسعمية"]


def number_words(n: int) -> str:
    """Arabic words for 0..999999, the way a person says them (the model reads words far better than digits).
    Used instead of NeMo's normaliser, which does not build on ARM servers."""
    if n < 20:
        return ONES[n]
    if n < 100:
        u, t = n % 10, n // 10
        return TENS[t] if u == 0 else f"{ONES[u]} و{TENS[t]}"
    if n < 1000:
        h, r = n // 100, n % 100
        return HUNDREDS[h] if r == 0 else f"{HUNDREDS[h]} و{number_words(r)}"
    if n < 1_000_000:
        k, r = n // 1000, n % 1000
        head = {1: "ألف", 2: "ألفين"}.get(k) or (f"{number_words(k)} آلاف" if k <= 10 else f"{number_words(k)} ألف")
        return head if r == 0 else f"{head} و{number_words(r)}"
    return str(n)


def spell_numbers(text: str) -> str:
    text = text.translate(str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789"))
    text = re.sub(r"(\d+)\s*[%٪]", lambda m: f"{m.group(1)} بالمية", text)
    return re.sub(r"\d+", lambda m: number_words(int(m.group())) if len(m.group()) <= 6 else m.group(), text)


def bare(word: str) -> str:
    return DIACRITICS.sub("", word).replace("ـ", "")


def prepare(text: str, fixes: dict, tashkeel) -> str:
    """Diacritise the line ourselves, then put back the owner's fixed pronunciations (brand names, dialect words):
    SILMA reads a fully diacritised line as it is."""
    text = spell_numbers(text.replace("*", "").strip())
    voweled = tashkeel(text) if tashkeel and len(DIACRITICS.findall(text)) < 3 else text
    if not fixes:
        return voweled
    words, src = voweled.split(" "), text.split(" ")
    out = []
    for i, w in enumerate(words):
        key = bare(w).strip(".,!?؟،:؛")
        tail = w[len(w.rstrip(".,!?؟،:؛")):]
        out.append(fixes[key] + tail if key in fixes else w)
    return " ".join(out)


def silma_batches(text: str) -> list[str]:
    """The texts SILMA actually sizes for a line (infer_process): chunks of up to 120 characters, the last word
    normalised and ". " appended at the end. Taken from the installed library so they always match it."""
    try:
        from silma_tts.infer.utils_infer import chunk_text, normalize_last_word
    except Exception:  # noqa: BLE001 - the line itself is a close enough stand-in
        return [text]
    batches = chunk_text(text, max_chars=120) or [text]
    last = normalize_last_word(batches[-1])
    if last and last[-1] not in ".,،؟؛:!?;":
        last = last.strip() + ". "
    return batches[:-1] + [last]


def speed_for(gen: str, ref_text: str, ref_seconds: float, rate: float | None, batches: list[str] | None = None) -> float:
    """The `speed` that makes a line last as long as the owner would take to say it.

    SILMA sizes a line from the reference's seconds per character: it counts every diacritic as a character (a
    fully diacritised line is ~1.8x longer than its letters) but only divides by a flat 1.3 for that, it counts the
    second of silence it appends to the reference as speech, and it slows chunks under 25 characters by another
    1.3. Run through the library itself, that asked for about twice his duration for every line, and the voice
    came out slow and flat, unlike him. Same arithmetic as infer_process, solved for `letters / rate` seconds."""
    letters = sum(ch.isalpha() for ch in gen)
    if not rate or rate <= 0 or not letters or not ref_text or ref_seconds <= 0:
        return 1.0
    ref_len = len(ref_text) + (1 if len(ref_text[-1].encode("utf-8")) == 1 else 0)  # it appends a space
    factor = 1.3 if TASHKEEL.search(gen) and len(TASHKEEL.findall(gen)) / len(gen) > 0.2 else 1.0
    estimate = sum(ref_seconds / ref_len * len(b) * (1.3 if len(b) < 25 else 1.0) for b in (batches or [gen]))
    return round(max(0.7, min(3.0, estimate / factor / (letters / rate))), 3)


def spoken_seconds(path: str) -> float:
    """Seconds from the first to the last sound of a generated line, the way the app trims it afterwards
    (app/video/voice.trim_silence: samples louder than 500, checked every 240)."""
    import soundfile as sf

    x, sr = sf.read(path, dtype="int16", always_2d=True)
    loud = [i for i in range(0, len(x), 240) if abs(int(x[i, 0])) > 500]
    return (loud[-1] - loud[0]) / sr if loud else 0.0


RESPONSE = 1.5  # length ~ speed ** -1.5: his trained model at speed s gave 0.43 of the target, at 0.43*s 1.53 of it


def speak(infer, text: str, out: str, speed: float, target: float | None, seconds=spoken_seconds) -> list[dict]:
    """Generate a line; when it comes out far from the owner's own length for it (`target` seconds), generate it
    once more with the speed scaled by what came out, and keep the closer of the two.

    How much of the time it is given the model fills with speech depends on the reference and the weights:
    measured 100% with SILMA's sample voice, ~65% with the base model on his reference and ~50% with the model
    trained on his recordings (it spoke a 1.6 s line in 0.8 s). So the length is measured, not assumed."""
    infer(text, out, speed)
    tries = [{"speed": speed, "audio": round(seconds(out), 2)}]
    if not target or not tries[0]["audio"] or 0.85 <= tries[0]["audio"] / target <= 1.2:
        return tries
    import os

    # the second try goes to its own file: the first one (a usable line) is replaced only by a better second one,
    # and a second try that fails or comes out empty leaves it as it was
    second = round(max(0.3, min(3.0, speed * (tries[0]["audio"] / target) ** (1 / RESPONSE))), 3)
    other = out + ".second.wav"
    try:
        infer(text, other, second)
        audio = round(seconds(other), 2)
    except Exception as exc:  # noqa: BLE001 - one failed retry must not lose a good line
        tries.append({"speed": second, "audio": 0, "error": str(exc)[:200]})
        tries[0]["kept"] = True
        _remove(other)
        return tries
    tries.append({"speed": second, "audio": audio})
    if not audio or abs(tries[0]["audio"] / target - 1) < abs(audio / target - 1):
        tries[0]["kept"] = True
        _remove(other)
    else:
        os.replace(other, out)
        tries[1]["kept"] = True
    return tries


def _remove(path: str) -> None:
    import os

    try:
        os.remove(path)
    except OSError:
        pass


def fill_seen(tries: list[dict], target: float | None, base: float) -> float | None:
    """The speed factor (on `base`, which gives a line exactly its target length on paper) at which this model
    would hit the target, from what each try gave: audio / target = (speed / (base * fill)) ** -RESPONSE. The app
    keeps the recent values and passes their median back as `fill`, so later lines start at the right speed and
    rarely need a second try."""
    if not target or not base:
        return None
    seen = sorted(t["speed"] / base * (t["audio"] / target) ** (1 / RESPONSE) for t in tries if t.get("audio"))
    return round(seen[len(seen) // 2], 3) if seen else None


def _reference(path: str, text: str):
    """The reference as SILMA will use it (silence trimmed, a second appended; cached by the library), and its
    length in seconds, so speed_for sees the same numbers as the model."""
    from pydub import AudioSegment
    from silma_tts.infer.utils_infer import preprocess_ref_audio_text

    ref, ref_text = preprocess_ref_audio_text(path, text, show_info=lambda *a: None)
    return ref_text, AudioSegment.from_file(ref).duration_seconds


def main() -> int:
    job = json.loads(sys.stdin.read())
    import torch

    torch.set_num_threads(int(job.get("threads") or 2))
    from silma_tts.api import SilmaTTS

    tts = SilmaTTS(device="cpu", force_tashkeel=True, enable_normalizer=False)  # numbers: spell_numbers()
    if job.get("ckpt"):  # the owner's fine-tuned weights
        from importlib.resources import files

        from cached_path import cached_path
        from hydra.utils import get_class
        from omegaconf import OmegaConf
        from silma_tts.infer.utils_infer import load_model

        cfg = OmegaConf.load(str(files("silma_tts").joinpath("config.yaml")))
        vocab = str(cached_path("hf://silma-ai/silma-tts/vocab.txt"))
        tts.ema_model = load_model(get_class(f"silma_tts.model.{cfg.model.backbone}"), cfg.model.arch, job["ckpt"],
                                   tts.mel_spec_type, vocab, tts.ode_method, False, "cpu")
    from silma_tts.infer import utils_infer

    model = utils_infer.load_tashkeel_model()
    fixes = {bare(k): v for k, v in (job.get("pronunciations") or {}).items()}
    try:
        ref_text, ref_seconds = _reference(job["ref"], job["ref_text"])
    except Exception:  # noqa: BLE001 - without it the line keeps SILMA's own estimate
        ref_text, ref_seconds = "", 0.0
    for ln in job["lines"]:
        t = time.time()
        text = prepare(ln["text"], fixes, lambda s: model.do_tashkeel(s))
        base = speed_for(text, ref_text, ref_seconds, job.get("rate"), silma_batches(text)) * float(job.get("speed") or 1.0)
        speed = round(max(0.3, min(3.0, base * float(job.get("fill") or 1.0))), 3)  # what this model was seen to do
        rate = job.get("rate")
        target = sum(ch.isalpha() for ch in text) / rate if rate else None

        def infer(gen, out, sp):
            tts.infer(ref_file=job["ref"], ref_text=job["ref_text"], gen_text=gen, file_wave=out,
                      seed=int(job.get("seed") or 7), speed=sp, nfe_step=int(job.get("steps") or 32),
                      remove_silence=True, show_info=lambda *a: None, normalize_numbers=False)
        try:
            tries = speak(infer, text, ln["out"], speed, target)
            print(json.dumps({"out": ln["out"], "ok": True, "text": text, "seconds": round(time.time() - t, 1),
                              "target": target and round(target, 2), "tries": tries,
                              "fill_seen": fill_seen(tries, target, base)}, ensure_ascii=False), flush=True)
        except Exception as exc:  # noqa: BLE001 - one bad line must not lose the others
            print(json.dumps({"out": ln["out"], "ok": False, "error": str(exc)[:300]}, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
