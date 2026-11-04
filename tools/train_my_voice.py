# %% [markdown]
# # تدريب نموذج على صوتك (SILMA TTS — مفتوح المصدر)
# 1. من القائمة فوق: **Runtime ← Change runtime type ← T4 GPU** ثم Save.
# 2. شغّل الخلايا بالترتيب (زر ▶ على كل خلية). الخلية الثالثة هتطلب منك ترفع ملف `my-voice-dataset.zip`
#    اللي نزّلته من صفحة «صوتي» ← «تدريب صوتي».
# 3. التدريب بياخد من ساعة لساعتين حسب كمية التسجيلات. سيب الصفحة مفتوحة.
# 4. آخر خلية بتنزّل ملف `model_mine.pt`: ارفعه في صفحة «صوتي» ← «تدريب صوتي» ← «رفع النموذج المدرّب».

# %%
import os, subprocess, sys
WORK = os.environ.get("WORK", "/content")
F5 = f"{WORK}/F5-TTS"
SILMA = f"{WORK}/silma-tts-weights"
def sh(cmd):
    print("$", cmd); subprocess.run(cmd, shell=True, check=True)
if not os.path.isdir(F5):
    sh(f"git clone --depth 1 --branch 1.1.7 https://github.com/SWivid/F5-TTS.git {F5}")
sh(f"cd {F5} && {sys.executable} -m pip install -q -e .")
sh(f"{sys.executable} -m pip install -q 'huggingface_hub[cli]'")
from huggingface_hub import snapshot_download
snapshot_download("silma-ai/silma-tts", local_dir=SILMA)
print("تمام: الأدوات اتثبتت")

# %%
import zipfile, glob, shutil
DATA_ZIP = os.environ.get("DATA_ZIP", "")
if not DATA_ZIP:
    from google.colab import files  # noqa: E402 (Colab only)
    up = files.upload()
    DATA_ZIP = f"{WORK}/" + next(iter(up))
DS = f"{WORK}/my_voice_raw"
shutil.rmtree(DS, ignore_errors=True)
zipfile.ZipFile(DATA_ZIP).extractall(DS)
rows = [ln.split("|", 1) for ln in open(f"{DS}/metadata.csv", encoding="utf-8").read().splitlines()[1:] if "|" in ln]
with open(f"{DS}/metadata_abs.csv", "w", encoding="utf-8") as f:
    f.write("audio_file|text\n")
    for p, t in rows:
        f.write(f"{DS}/{p}|{t.strip()}\n")
import soundfile as sf
minutes = sum(sf.info(f"{DS}/{p}").duration for p, _ in rows) / 60
print(f"{len(rows)} تسجيل — {minutes:.1f} دقيقة من صوتك")

# %%
NAME = "my_voice"
OUT = f"{F5}/data/{NAME}_char"
sh(f"cd {F5} && {sys.executable} src/f5_tts/train/datasets/prepare_csv_wavs.py {DS}/metadata_abs.csv {OUT}")
# SILMA's own vocabulary, training script and model config (after preparing: the script writes a default vocab)
shutil.copy(f"{SILMA}/vocab.txt", f"{OUT}/vocab.txt")
if os.path.isfile(f"{SILMA}/finetune_cli.py"):
    shutil.copy(f"{SILMA}/finetune_cli.py", f"{F5}/src/f5_tts/train/finetune_cli.py")
shutil.copy(f"{SILMA}/config.yaml", f"{F5}/src/f5_tts/configs/F5TTS_v1_Base.yaml")
print("البيانات جاهزة")

# %%
EPOCHS = int(os.environ.get("EPOCHS") or max(20, min(80, round(1200 / max(minutes, 1)))))  # less data -> more passes
print("عدد الدورات:", EPOCHS)
sh(f"cd {F5} && accelerate launch --mixed_precision={'fp16' if os.environ.get('CPU') != '1' else 'no'} "
   f"src/f5_tts/train/finetune_cli.py --exp_name F5TTS_v1_Base --dataset_name {NAME} --finetune "
   f"--pretrain {SILMA}/model.pt --tokenizer char --learning_rate 1e-5 --batch_size_per_gpu "
   f"{os.environ.get('BATCH', '3200')} --batch_size_type frame --max_samples 64 --epochs {EPOCHS} "
   f"--num_warmup_updates {os.environ.get('WARMUP', '200')} --save_per_updates 100000 "
   f"--last_per_updates {os.environ.get('LAST_EVERY', '300')} --keep_last_n_checkpoints 0")

# %%
import torch
ckpt = f"{F5}/ckpts/{NAME}/model_last.pt"
state = torch.load(ckpt, map_location="cpu", weights_only=True)
ema = state.get("ema_model_state_dict") or {}
weights = ({k.replace("ema_model.", ""): v.half() for k, v in ema.items() if k not in ("initted", "step")}
           if ema else {k: v.half() for k, v in state["model_state_dict"].items()})
for key in ("mel_spec.mel_stft.mel_scale.fb", "mel_spec.mel_stft.spectrogram.window"):
    weights.pop(key, None)
torch.save({"model_state_dict": weights}, f"{WORK}/model_mine.pt")
print(f"model_mine.pt: {os.path.getsize(f'{WORK}/model_mine.pt') / 1e6:.0f} MB")
if not os.environ.get("DATA_ZIP"):
    from google.colab import files  # noqa: E402
    files.download(f"{WORK}/model_mine.pt")
