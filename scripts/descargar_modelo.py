"""Descarga el modelo SAM 3 (ONNX) desde Hugging Face a una carpeta local.

Lo usan las etapas test y build/promote del pipeline. El modelo nunca se guarda en el repositorio:
su ubicación viene de las variables de entorno SAM3_REPO_ID, SAM3_REVISION y SAM3_VARIANT.

    python scripts/descargar_modelo.py --dir models
"""
from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import sam3  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dir", default=os.getenv("SAM3_MODEL_DIR", "models"), help="carpeta destino")
    ap.add_argument("--variant", default=os.getenv("SAM3_VARIANT", "q4"))
    ap.add_argument("--repo", default=sam3.REPO_ID, help="repo de Hugging Face (SAM3_REPO_ID)")
    ap.add_argument("--revision", default=sam3.REVISION, help="rama, tag o commit (SAM3_REVISION)")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    model_dir = Path(a.dir)
    sam3.ensure_models(model_dir, a.variant, a.repo, a.revision)
    sfx = sam3._suffix(a.variant)
    files = [model_dir / "onnx" / f"{c}{sfx}.onnx" for c in sam3.COMPONENTS] + [model_dir / "tokenizer.json"]
    missing = [str(f) for f in files if not f.exists()]
    if missing:
        sys.exit(f"Faltan archivos del modelo: {missing}")
    total = sum(p.stat().st_size for p in model_dir.rglob("*") if p.is_file())
    print(f"Modelo {sam3.model_version(a.variant, a.repo, a.revision)} listo en {model_dir} ({total / 1e6:.0f} MB)")


if __name__ == "__main__":
    main()
