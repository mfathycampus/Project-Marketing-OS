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
TIMEOUT_BASE, TIMEOUT_PER_LINE = 300, 600  # CPU: loading ~1 min; a line ~2-3 min, twice when its length is corrected
LOCK_WAIT = 3600  # one generation at a time on the server: two at once each take twice as long
STEPS = 32  # SILMA defaults to 16: faster, but the voice comes out duller and less like him


class CloneError(RuntimeError):
    pass


def available() -> bool:
    return Path(settings.voice_clone_python).is_file() and WORKER.is_file()


def generate(lines: list[str], ref: str, ref_text: str, ckpt: str = "", pronunciations: dict | None = None,
             runner=None, rate: float | None = None, fill: float | None = None,
             report: list | None = None) -> list[bytes | None]:
    """WAV bytes per line (None for a line that failed), in the narration format (24 kHz mono, trimmed).
    `rate`: his speaking pace in letters per second (voice_studio.speaking_rate); lines are sized to it.
    `fill`: how much of its time this model and reference fill with speech, learned from earlier lines
    (voice_studio.learn_fill); `report` receives the engine's result for each line (its measured fill)."""
    if not lines:
        return []
    from app.video import voice

    with tempfile.TemporaryDirectory() as tmp:
        outs = [str(Path(tmp) / f"l{i}.wav") for i in range(len(lines))]
        job = {"ref": ref, "ref_text": ref_text, "ckpt": ckpt or "", "pronunciations": pronunciations or {},
               "threads": settings.voice_clone_threads, "steps": STEPS, "rate": rate, "fill": fill,
               "lines": [{"text": t, "out": o} for t, o in zip(lines, outs)]}
        results = (runner or _run)(job, TIMEOUT_BASE + TIMEOUT_PER_LINE * len(lines)) or []
        if report is not None:
            report.extend(results)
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


class _OneAtATime:
    """A lock file in the shared storage folder (the web app and the worker service each have a private /tmp):
    generations wait for each other instead of running side by side on the same CPU."""

    def __init__(self, wait: int = LOCK_WAIT):
        self.wait, self.f = wait, None

    def __enter__(self):
        import time

        path = Path(settings.storage_dir) / "voice" / ".generating.lock"
        path.parent.mkdir(parents=True, exist_ok=True)
        self.f = open(path, "a+")
        until = time.monotonic() + self.wait
        while True:
            try:
                _lock(self.f)
                return self
            except OSError:  # held by another generation (BlockingIOError on Linux, PermissionError on Windows)
                if time.monotonic() > until:
                    self.f.close()
                    raise CloneError("فيه توليد صوت تاني شغّال من مدة طويلة؛ جرّب بعد شوية") from None
                time.sleep(min(2, max(0.05, self.wait / 10)))

    def __exit__(self, *exc):
        try:
            _unlock(self.f)
        finally:
            self.f.close()  # closing releases the lock as well


def _lock(f) -> None:
    """Exclusive, non-blocking lock on the whole file: flock on Linux (the server), msvcrt on Windows (local)."""
    try:
        import fcntl
    except ImportError:
        import msvcrt

        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        return
    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock(f) -> None:
    try:
        import fcntl
    except ImportError:
        import msvcrt

        f.seek(0)
        try:
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
        return
    fcntl.flock(f, fcntl.LOCK_UN)


def _run(job: dict, timeout: int) -> list[dict]:
    if not available():
        raise CloneError("محرك صوتك غير مثبت على السيرفر: شغّل sudo /opt/marketing-os/deploy/setup-voice-clone.sh")
    try:
        import os

        venv = Path(settings.voice_clone_python).parents[1]  # not resolve(): the venv python is a symlink
        env = {**os.environ, "HF_HOME": str(venv / "hf")}  # the models the setup script downloaded
        with _OneAtATime():
            proc = subprocess.run([settings.voice_clone_python, str(WORKER)], input=json.dumps(job, ensure_ascii=False),
                                  capture_output=True, text=True, timeout=timeout, env=env)
    except subprocess.TimeoutExpired as exc:
        raise CloneError("توليد صوتك أخذ وقت أطول من اللازم") from exc
    if proc.returncode != 0:
        raise CloneError(f"فشل توليد صوتك: {(proc.stderr or '').strip()[-400:]}")
    results = []
    for line in proc.stdout.splitlines():
        if line.startswith('{"out"'):
            r = json.loads(line)
            results.append(r)
            if not r.get("ok"):
                log.warning("voice line failed: %s", r.get("error"))
            else:
                log.info("voice line: %s", {k: r.get(k) for k in ("seconds", "target", "tries", "fill_seen")})
    return results
