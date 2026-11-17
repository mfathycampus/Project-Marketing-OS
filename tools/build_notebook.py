"""Builds tools/train_my_voice.ipynb from tools/train_my_voice.py (the source; cells start with "# %%").

    python tools/build_notebook.py

tests/test_voice_studio.py checks that the notebook the app serves matches this source."""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def cells(source: str) -> list[dict]:
    out = []
    for chunk in source.split("# %%")[1:]:
        head, _, body = chunk.partition("\n")
        body = body.strip("\n")
        if head.strip() == "[markdown]":
            text = "\n".join(line[2:] if line.startswith("# ") else line.lstrip("#") for line in body.split("\n"))
            out.append({"cell_type": "markdown", "metadata": {}, "source": text.splitlines(keepends=True)})
        else:
            out.append({"cell_type": "code", "execution_count": None, "metadata": {}, "outputs": [],
                        "source": body.splitlines(keepends=True)})
    return out


def notebook(source: str) -> dict:
    return {"cells": cells(source), "nbformat": 4, "nbformat_minor": 0,
            "metadata": {"accelerator": "GPU", "colab": {"provenance": []},
                         "kernelspec": {"name": "python3", "display_name": "Python 3"}}}


if __name__ == "__main__":
    nb = notebook((HERE / "train_my_voice.py").read_text(encoding="utf-8"))
    (HERE / "train_my_voice.ipynb").write_text(json.dumps(nb, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{len(nb['cells'])} cells", file=sys.stderr)
