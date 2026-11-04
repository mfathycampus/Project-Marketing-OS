"""Speak lines in the owner's voice with SILMA TTS (Apache-2.0, open source), on CPU.

Runs in its own Python environment (deploy/setup-voice-clone.sh), never imported by the app: the app writes a job
as JSON on stdin and reads one JSON line per finished line on stdout.

    {"ref": "/path/ref.wav", "ref_text": "exact words of ref", "ckpt": "/path/model_mine.pt" | "",
     "pronunciations": {"جرب": "جَرِّبْ"}, "lines": [{"text": "...", "out": "/path/out.wav"}], "steps": 16}

A fine-tuned checkpoint (trained on the owner's recordings, tools/train_my_voice.ipynb) replaces the base
weights; without one, the voice is cloned from the reference clip alone.
"""
import json
import re
import sys
import time

DIACRITICS = re.compile(r"[ً-ْٰ]")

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
    for ln in job["lines"]:
        t = time.time()
        text = prepare(ln["text"], fixes, lambda s: model.do_tashkeel(s))
        try:
            wav, sr, _ = tts.infer(ref_file=job["ref"], ref_text=job["ref_text"], gen_text=text, file_wave=ln["out"],
                                   seed=int(job.get("seed") or 7), speed=float(job.get("speed") or 1.0),
                                   nfe_step=int(job.get("steps") or 16), remove_silence=True, show_info=lambda *a: None,
                                   normalize_numbers=False)
            print(json.dumps({"out": ln["out"], "ok": True, "text": text, "seconds": round(time.time() - t, 1),
                              "audio": round(len(wav) / sr, 2)}, ensure_ascii=False), flush=True)
        except Exception as exc:  # noqa: BLE001 - one bad line must not lose the others
            print(json.dumps({"out": ln["out"], "ok": False, "error": str(exc)[:300]}, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
