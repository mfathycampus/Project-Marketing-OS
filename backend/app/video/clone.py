"""The owner's voice, generated: lines he never recorded, spoken in his voice by an open-source model.

SILMA TTS (Apache-2.0) runs in its own Python environment (deploy/setup-voice-clone.sh installs it) through
voice_engine/silma_worker.py, so the web app never loads PyTorch. It clones the voice from one of his clean
recordings (whose exact words we know), or uses weights fine-tuned on his recordings when he uploaded them.
"""
import json
import logging
import subprocess
import tempfile
from pathlib import Path

from app.config import settings

log = logging.getLogger(__name__)
WORKER = Path(__file__).resolve().parents[2] / "voice_engine" / "silma_worker.py"
TIMEOUT_BASE, TIMEOUT_PER_LINE = 240, 360  # CPU: model load ~30 s, then roughly 20x real time per line
STEPS = 32  # SILMA defaults to 16: faster, but the voice comes out duller and less like him


class CloneError(RuntimeError):
    pass


def available() -> bool:
    return Path(settings.voice_clone_python).is_file() and WORKER.is_file()


def generate(lines: list[str], ref: str, ref_text: str, ckpt: str = "", pronunciations: dict | None = None,
             runner=None, rate: float | None = None) -> list[bytes | None]:
    """WAV bytes per line (None for a line that failed), in the narration format (24 kHz mono, trimmed).
    `rate`: his speaking pace in letters per second (voice_studio.speaking_rate); lines are sized to it."""
    if not lines:
        return []
    from app.video import voice

    with tempfile.TemporaryDirectory() as tmp:
        outs = [str(Path(tmp) / f"l{i}.wav") for i in range(len(lines))]
        job = {"ref": ref, "ref_text": ref_text, "ckpt": ckpt or "", "pronunciations": pronunciations or {},
               "threads": settings.voice_clone_threads, "steps": STEPS, "rate": rate,
               "lines": [{"text": t, "out": o} for t, o in zip(lines, outs)]}
        (runner or _run)(job, TIMEOUT_BASE + TIMEOUT_PER_LINE * len(lines))
        result = []
        for o in outs:
            p = Path(o)
            if not p.is_file() or p.stat().st_size < 1000:
                result.append(None)
                continue
            try:  # same clean-up as a recording: narration rate, silence trimmed
                result.append(voice.trim_silence(voice._to_wav(p)))
            except Exception:  # noqa: BLE001
                log.exception("generated line unreadable: %s", o)
                result.append(None)
        return result


def _run(job: dict, timeout: int) -> None:
    if not available():
        raise CloneError("محرك صوتك غير مثبت على السيرفر: شغّل sudo /opt/marketing-os/deploy/setup-voice-clone.sh")
    try:
        import os

        venv = Path(settings.voice_clone_python).parents[1]  # not resolve(): the venv python is a symlink
        env = {**os.environ, "HF_HOME": str(venv / "hf")}  # the models the setup script downloaded
        proc = subprocess.run([settings.voice_clone_python, str(WORKER)], input=json.dumps(job, ensure_ascii=False),
                              capture_output=True, text=True, timeout=timeout, env=env)
    except subprocess.TimeoutExpired as exc:
        raise CloneError("توليد صوتك أخذ وقت أطول من اللازم") from exc
    if proc.returncode != 0:
        raise CloneError(f"فشل توليد صوتك: {(proc.stderr or '').strip()[-400:]}")
    for line in proc.stdout.splitlines():
        if line.startswith('{"out"'):
            r = json.loads(line)
            if not r.get("ok"):
                log.warning("voice line failed: %s", r.get("error"))
