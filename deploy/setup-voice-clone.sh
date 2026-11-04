#!/usr/bin/env bash
# Installs the open-source engine that speaks new video lines in the owner's voice (SILMA TTS, Apache-2.0).
# It lives in its own Python environment so the web app never loads PyTorch. Run once (takes 10-20 minutes,
# downloads ~3 GB), then pick "صوتي (توليد تلقائي)" in the brand page.
#
#   sudo /opt/marketing-os/deploy/setup-voice-clone.sh
set -Eeuo pipefail
APP_DIR=${APP_DIR:-/opt/marketing-os}
VENV=${VENV:-$APP_DIR/tts-venv}
APP_USER=${APP_USER:-mos}
export HF_HOME="$VENV/hf"

say() { echo -e "\n==> $*"; }
free_gb=$(df -BG --output=avail "$APP_DIR" | tail -1 | tr -dc 0-9)
if (( free_gb < 8 )); then echo "Not enough disk: ${free_gb} GB free, about 8 GB needed" >&2; exit 1; fi

say "1/4 system packages"
apt-get install -y -qq python3-venv python3-dev build-essential ffmpeg >/dev/null

say "2/4 Python environment ($VENV)"
[[ -x "$VENV/bin/python" ]] || python3 -m venv "$VENV"
"$VENV/bin/pip" install -q --upgrade pip wheel
"$VENV/bin/pip" install -q --index-url https://download.pytorch.org/whl/cpu torch torchaudio torchcodec

say "3/4 SILMA TTS"
# silma-tts asks for NeMo's text normaliser (needs pynini/OpenFst, which has no ARM build) and for gradio and a GPU
# torchvision (not needed here): install it without them. Numbers are spelled out by voice_engine/silma_worker.py.
"$VENV/bin/pip" install -q --no-deps silma-tts
"$VENV/bin/pip" install -q cached_path catt_tashkeel click ema_pytorch hydra-core librosa matplotlib numpy pydub \
  safetensors soundfile tomli torchdiffeq tqdm transformers transformers_stream_generator unidecode vocos \
  x_transformers huggingface_hub
"$VENV/bin/pip" uninstall -y -q torchvision >/dev/null 2>&1 || true
"$VENV/bin/pip" install -q --force-reinstall --no-deps --index-url https://download.pytorch.org/whl/cpu torchcodec
SP="$("$VENV/bin/python" -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')"
if ! "$VENV/bin/python" -c "import nemo_text_processing" 2>/dev/null; then
  mkdir -p "$SP/nemo_text_processing/text_normalization"
  touch "$SP/nemo_text_processing/__init__.py" "$SP/nemo_text_processing/text_normalization/__init__.py"
  cat > "$SP/nemo_text_processing/text_normalization/normalize.py" <<'PY'
class Normalizer:  # stand-in for NeMo: Marketing OS spells numbers out itself (voice_engine/silma_worker.py)
    def __init__(self, *args, **kwargs):
        pass

    def normalize(self, text, *args, **kwargs):
        return text
PY
fi
"$VENV/bin/python" -c "from silma_tts.api import SilmaTTS" || { echo "SILMA did not import: see above" >&2; exit 1; }

say "4/4 downloading the model and a first test (a few minutes on CPU)"
ref="$("$VENV/bin/python" -c 'from importlib.resources import files; print(files("silma_tts").joinpath("infer/ref_audio_samples/ar.ref.24k.wav"))')"
out=$(mktemp -d)
printf '{"ref": "%s", "ref_text": "ويدقق النظر في القرآن الكريم وسائر الكتب السماوية ويتبع مسالك الرسل العظام عليهم الصلاة والسلام.", "lines": [{"text": "تم تثبيت محرك الصوت بنجاح.", "out": "%s/t.wav"}]}' "$ref" "$out" \
  | "$VENV/bin/python" "$APP_DIR/backend/voice_engine/silma_worker.py" 2>/dev/null | grep '^{"out"' || true
if [[ ! -s "$out/t.wav" ]]; then echo "The test sentence was not generated: see the messages above" >&2; exit 1; fi
rm -rf "$out"
chown -R "$APP_USER":"$APP_USER" "$VENV"
echo
echo "Voice engine ready. In the app: brand page -> صوت الفيديو -> صوتي (توليد تلقائي)."
