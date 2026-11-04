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


def bare(word: str) -> str:
    return DIACRITICS.sub("", word).replace("ـ", "")


def prepare(text: str, fixes: dict, tashkeel) -> str:
    """Diacritise the line ourselves, then put back the owner's fixed pronunciations (brand names, dialect words):
    SILMA reads a fully diacritised line as it is."""
    text = text.replace("*", "").strip()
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

    tts = SilmaTTS(device="cpu", force_tashkeel=True)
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
                                   nfe_step=int(job.get("steps") or 16), remove_silence=True, show_info=lambda *a: None)
            print(json.dumps({"out": ln["out"], "ok": True, "text": text, "seconds": round(time.time() - t, 1),
                              "audio": round(len(wav) / sr, 2)}, ensure_ascii=False), flush=True)
        except Exception as exc:  # noqa: BLE001 - one bad line must not lose the others
            print(json.dumps({"out": ln["out"], "ok": False, "error": str(exc)[:300]}, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
