# %% [markdown]
# # تدريب نموذج على صوتك (SILMA TTS — مفتوح المصدر)
# 1. من القائمة فوق: **Runtime ← Change runtime type ← T4 GPU** ثم Save.
# 2. شغّل الخلايا بالترتيب (زر ▶ على كل خلية، واستنى لحد ما تخلص قبل اللي بعدها).
#    الخلية التانية هتطلب منك ترفع ملف `my-voice-dataset.zip` اللي نزّلته من صفحة «صوتي» ← «تدريب صوتي».
# 3. التدريب بياخد حوالي ساعة حسب كمية التسجيلات. سيب الصفحة مفتوحة.
# 4. آخر خلية بتنزّل ملف `model_mine.pt`: ارفعه في صفحة «صوتي» ← «تدريب صوتي» ← «رفع النموذج المدرّب».
#
# لو أي خلية وقفت بخطأ: صوّر آخر سطور الرسالة الحمرا وابعتها.

# %%
# 1) الأدوات: كود تدريب F5-TTS 1.1.7 (اللي SILMA مبني عليه)، وأوزان SILMA، ونموذج التشكيل اللي SILMA بيستخدمه.
# كل الشغل التقيل بيتعمل في عمليات منفصلة (sh) عشان المكتبات اللي بتتثبت هنا ما تتعارضش مع اللي محمّل في الصفحة.
import os, shlex, subprocess, sys
WORK = os.environ.get("WORK", "/content")
F5 = f"{WORK}/F5-TTS"
SILMA = f"{WORK}/silma-tts-weights"
# pinned sources: the same code and weights every run (a new upstream release cannot change the training silently)
F5_TAG = "1.1.7"
SILMA_REVISION = "226dd7a65cadf51f9a6dbe3953fc89003b3844d5"  # silma-ai/silma-tts on Hugging Face, 2026-08-23
PY = sys.executable
def sh(args, cwd=None):
    """Run one program with its arguments as a list (no shell): a file name with spaces or ; $ ` in it stays a
    file name and can never become a command."""
    print("$", shlex.join(args), flush=True); subprocess.run(args, cwd=cwd, check=True)
if not os.path.isdir(F5):
    sh(["git", "clone", "-q", "--depth", "1", "--branch", F5_TAG, "https://github.com/SWivid/F5-TTS.git", F5])
# F5-TTS 1.1.7 pins numpy 1.26 (no build for Colab's Python 3.13), an old gradio and pydantic: install it without
# its pins and keep Colab's own torch and numpy. gradio (its web UI) is not needed to train.
sh([PY, "-m", "pip", "install", "-q", "--no-deps", "-e", "."], cwd=F5)
sh([PY, "-m", "pip", "install", "-q", "accelerate", "cached_path", "click", "datasets", "ema_pytorch>=0.5.2",
    "hydra-core>=1.3.0", "jieba", "librosa", "matplotlib", "pydub", "pypinyin", "safetensors", "soundfile", "tomli",
    "torchdiffeq", "tqdm>=4.65.0", "transformers", "transformers_stream_generator", "unidecode", "vocos", "wandb",
    "x_transformers>=1.31.14", "catt_tashkeel==1.0.2", "huggingface_hub>=0.23"])
# Read the recordings with soundfile: newer torchaudio needs an extra decoder (torchcodec) matched to the torch build
for path, old, new in [
        (f"{F5}/src/f5_tts/model/dataset.py", "audio, source_sample_rate = torchaudio.load(audio_path)",
         "import soundfile as _sf; _a, source_sample_rate = _sf.read(audio_path, dtype='float32', always_2d=True); "
         "audio = torch.from_numpy(_a.T.copy())"),
        (f"{F5}/src/f5_tts/train/datasets/prepare_csv_wavs.py", "audio, sample_rate = torchaudio.load(audio_path)",
         "import soundfile as _sf, torch; _a, sample_rate = _sf.read(audio_path, dtype='float32', always_2d=True); "
         "audio = torch.from_numpy(_a.T.copy())")]:
    code = open(path, encoding="utf-8").read()
    if old in code:
        open(path, "w", encoding="utf-8").write(code.replace(old, new, 1))
sh([PY, "-c", "import sys; from huggingface_hub import snapshot_download; snapshot_download('silma-ai/silma-tts', "
    "revision=sys.argv[2], local_dir=sys.argv[1], allow_patterns=['model.pt', 'vocab.txt', 'finetune_cli.py', "
    "'config.yaml'])", SILMA, SILMA_REVISION])
print("تمام: الأدوات اتثبتت")

# %%
# 2) تسجيلاتك
DATA_ZIP = os.environ.get("DATA_ZIP", "")
if not DATA_ZIP:
    from google.colab import files  # Colab only
    up = files.upload()
    DATA_ZIP = f"{WORK}/" + next(iter(up))
print("الملف:", DATA_ZIP)

# %%
# 3) تجهيز البيانات بنفس شكل الكلام وقت التوليد: الأرقام بالكلام، والنص متشكّل بنفس نموذج التشكيل.
DS = f"{WORK}/my_voice"  # wavs/ + metadata.csv (file|text), الشكل اللي prepare_csv_wavs.py مستنيه
NAME = "my_voice"
OUT = f"{F5}/data/{NAME}_char"
PREP = r'''
import csv, re, shutil, sys, zipfile
import soundfile as sf
from catt_tashkeel import CATTEncoderOnly

ds, data_zip, vocab_path = sys.argv[1:4]
shutil.rmtree(ds, ignore_errors=True)
MAX_FILES, MAX_BYTES = 5000, 3 * 1024 ** 3  # far above any real dataset; a zip bomb stops here
def safe_extract(path, dest):
    """Only wavs/<name>.wav and metadata.csv, each inside `dest`: a member named ../x or /x, a link, or an
    archive that unpacks to more than MAX_BYTES is refused before anything is written."""
    import os, posixpath
    os.makedirs(dest, exist_ok=True)
    root = os.path.realpath(dest)
    with zipfile.ZipFile(path) as z:
        members = [m for m in z.infolist() if not m.is_dir()]
        if len(members) > MAX_FILES or sum(m.file_size for m in members) > MAX_BYTES:
            sys.exit("الملف أكبر من المتوقع: نزّل my-voice-dataset.zip من جديد من صفحة «صوتي»")
        for m in members:
            name = posixpath.normpath(m.filename.replace(chr(92), "/"))
            ok = name == "metadata.csv" or (name.startswith("wavs/") and name.endswith(".wav") and name.count("/") == 1)
            link = (m.external_attr >> 16) & 0o170000 == 0o120000
            target = os.path.realpath(os.path.join(root, name))
            if not ok or link or not target.startswith(root + os.sep):
                sys.exit(f"ملف غير متوقع داخل الأرشيف: {m.filename!r}. استخدم الملف اللي نزّلته من صفحة «صوتي»")
        for m in members:
            z.extract(m, root)
safe_extract(data_zip, ds)
rows = [r for r in csv.reader(open(f"{ds}/metadata.csv", encoding="utf-8-sig"), delimiter="|")][1:]
rows = [(r[0].strip(), r[1].strip()) for r in rows if len(r) >= 2 and r[1].strip()]
shutil.copy(f"{ds}/metadata.csv", f"{ds}/metadata_raw.csv")

DIACRITICS = re.compile(r"[ً-ْٰ]")
ONES = ["صفر", "واحد", "اثنين", "ثلاثة", "أربعة", "خمسة", "ستة", "سبعة", "ثمانية", "تسعة", "عشرة", "أحد عشر",
        "اثنا عشر", "ثلاثة عشر", "أربعة عشر", "خمسة عشر", "ستة عشر", "سبعة عشر", "ثمانية عشر", "تسعة عشر"]
TENS = ["", "", "عشرين", "ثلاثين", "أربعين", "خمسين", "ستين", "سبعين", "ثمانين", "تسعين"]
HUNDREDS = ["", "مية", "ميتين", "ثلاثمية", "أربعمية", "خمسمية", "ستمية", "سبعمية", "ثمانمية", "تسعمية"]
def words(n):  # same as voice_engine/silma_worker.py: numbers the way they are said
    if n < 20: return ONES[n]
    if n < 100: return TENS[n // 10] if n % 10 == 0 else f"{ONES[n % 10]} و{TENS[n // 10]}"
    if n < 1000: return HUNDREDS[n // 100] if n % 100 == 0 else f"{HUNDREDS[n // 100]} و{words(n % 100)}"
    if n < 1000000:
        k, r = n // 1000, n % 1000
        head = {1: "ألف", 2: "ألفين"}.get(k) or (f"{words(k)} آلاف" if k <= 10 else f"{words(k)} ألف")
        return head if r == 0 else f"{head} و{words(r)}"
    return str(n)
def spell(t):
    t = t.translate(str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789"))
    t = re.sub(r"(\d+)\s*[%٪]", lambda m: f"{m.group(1)} بالمية", t)
    return re.sub(r"\d+", lambda m: words(int(m.group())) if len(m.group()) <= 6 else m.group(), t)

model = CATTEncoderOnly()
vocab = set(open(vocab_path, encoding="utf-8").read().split("\n"))
out, minutes, unknown = [], 0.0, set()
for path, text in rows:
    t = spell(text.replace("*", "").strip())
    if len(DIACRITICS.findall(t)) < 3:
        t = model.do_tashkeel(t)
    unknown |= {c for c in t if c not in vocab}
    out.append((path, t))
    minutes += sf.info(f"{ds}/{path}").duration / 60
with open(f"{ds}/metadata.csv", "w", encoding="utf-8", newline="") as f:
    f.write("audio_file|text\n")
    for path, t in out:
        f.write(f"{path}|{t}\n")
print(f"{len(out)} تسجيل — {minutes:.1f} دقيقة من صوتك")
print("مثال:", out[0][1])
if unknown:
    print("حروف مش في قاموس النموذج (هتتجاهل):", "".join(sorted(unknown)))
open(f"{ds}/minutes.txt", "w").write(f"{minutes:.2f}")
'''
open(f"{WORK}/prep.py", "w", encoding="utf-8").write(PREP)
sh([PY, f"{WORK}/prep.py", DS, DATA_ZIP, f"{SILMA}/vocab.txt"])
# F5-TTS 1.1.7 never flushes its last batch of rows (no writer.finalize()): up to 99 recordings would be lost
PREPARE = f"{F5}/src/f5_tts/train/datasets/prepare_csv_wavs.py"
code = open(PREPARE, encoding="utf-8").read()
if "writer.finalize()" not in code:
    code = code.replace("            writer.write(line)\n", "            writer.write(line)\n        writer.finalize()\n", 1)
    open(PREPARE, "w", encoding="utf-8").write(code)
sh([PY, PREPARE, DS, OUT], cwd=F5)
import json
kept = len(json.load(open(f"{OUT}/duration.json"))["duration"])
print(f"اتجهز للتدريب: {kept} تسجيل")
# SILMA's vocabulary (after preparing: the script writes the default one) and its patched training script,
# which builds the SILMA model (768 x 18 layers) instead of the bigger F5 base
import shutil
shutil.copy(f"{SILMA}/vocab.txt", f"{OUT}/vocab.txt")
code = open(f"{SILMA}/finetune_cli.py", encoding="utf-8").read()  # Colab has 2 CPUs: 16 loader processes only eat RAM
code = code.replace("resumable_with_seed=666,", f"num_workers={max(1, int(os.environ.get('WORKERS', '2')))}, resumable_with_seed=666,", 1)
open(f"{F5}/src/f5_tts/train/finetune_cli.py", "w", encoding="utf-8").write(code)
shutil.copy(f"{SILMA}/config.yaml", f"{F5}/src/f5_tts/configs/F5TTS_v1_Base.yaml")
minutes = float(open(f"{DS}/minutes.txt").read())
print("البيانات جاهزة")

# %%
# 4) التدريب (حوالي ساعة على T4)
# SILMA's model.pt is a full training state (update 59080, its optimizer, an LR schedule at its end, EMA at step
# 646330). Handed to F5's trainer as is, the trainer "resumes" it: every epoch is skipped as already done and the
# learning rate is ~0, so the result is SILMA unchanged. Start from its weights only, with the EMA counter at 0 so
# the averaged weights (the ones exported below) follow the fine-tuning instead of staying at SILMA's.
INIT = r'''
import sys, torch
src, dst = sys.argv[1:3]
ema = torch.load(src, map_location="cpu", weights_only=True)["ema_model_state_dict"]
ema["step"] = torch.zeros_like(ema["step"])
torch.save({"ema_model_state_dict": ema}, dst)
'''
open(f"{WORK}/init.py", "w", encoding="utf-8").write(INIT)
sh([PY, f"{WORK}/init.py", f"{SILMA}/model.pt", f"{WORK}/model_init.pt"])
shutil.rmtree(f"{F5}/ckpts/{NAME}", ignore_errors=True)  # a fresh start every time this cell runs
EPOCHS = int(os.environ.get("EPOCHS") or max(20, min(80, round(1200 / max(minutes, 1)))))  # less data -> more passes
print("عدد الدورات:", EPOCHS)
sh([PY, "-m", "accelerate.commands.launch", "--num_processes", "1", "--num_machines", "1", "--dynamo_backend", "no",
    f"--mixed_precision={'no' if os.environ.get('CPU') == '1' else 'fp16'}",
    "src/f5_tts/train/finetune_cli.py", "--exp_name", "F5TTS_v1_Base", "--dataset_name", NAME, "--finetune",
    "--pretrain", f"{WORK}/model_init.pt", "--tokenizer", "char", "--learning_rate", "1e-5", "--batch_size_per_gpu",
    os.environ.get("BATCH", "3200"), "--batch_size_type", "frame", "--max_samples", "64", "--epochs", str(EPOCHS),
    "--num_warmup_updates", os.environ.get("WARMUP", "200"), "--save_per_updates", "100000",
    "--last_per_updates", os.environ.get("LAST_EVERY", "300"), "--keep_last_n_checkpoints", "0"], cwd=F5)

# %%
# 5) ملف النموذج: أوزان EMA بنصف الحجم، بالشكل اللي السيرفر بيحمّله (voice_engine/silma_worker.py)
EXPORT = r'''
import sys, torch
src, dst = sys.argv[1:3]
state = torch.load(src, map_location="cpu", weights_only=True)
ema = state.get("ema_model_state_dict") or {}
weights = ({k.replace("ema_model.", ""): v.half() for k, v in ema.items() if k not in ("initted", "step")}
           if ema else {k: v.half() for k, v in state["model_state_dict"].items()})
for key in ("mel_spec.mel_stft.mel_scale.fb", "mel_spec.mel_stft.spectrogram.window"):
    weights.pop(key, None)
torch.save({"model_state_dict": weights}, dst)
print(f"تحديثات التدريب: {state.get('update', state.get('step', '?'))}")
'''
open(f"{WORK}/export.py", "w", encoding="utf-8").write(EXPORT)
sh([PY, f"{WORK}/export.py", f"{F5}/ckpts/{NAME}/model_last.pt", f"{WORK}/model_mine.pt"])
print(f"model_mine.pt: {os.path.getsize(f'{WORK}/model_mine.pt') / 1e6:.0f} MB")
if not os.environ.get("DATA_ZIP"):
    from google.colab import files  # Colab only
    files.download(f"{WORK}/model_mine.pt")
