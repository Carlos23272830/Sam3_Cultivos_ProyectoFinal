"""Descarga los datos de prueba (imágenes satelitales + manifest.json) a una carpeta local.

Los datos de prueba no están en el repositorio: la etapa test del pipeline los obtiene de aquí.
Orígenes aceptados (TEST_DATA_URI):

    gs://bucket/test-data                      bucket de Cloud Storage
    hf://datasets/usuario/repo[@revision]      dataset de Hugging Face
    /ruta/local                                carpeta local (desarrollo)

    python scripts/descargar_datos_prueba.py --origen gs://mi-bucket/test-data --dir test_data
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path


def desde_gcs(uri: str, dest: Path) -> int:
    from google.cloud import storage

    bucket_name, _, prefix = uri[len("gs://"):].partition("/")
    prefix = prefix.rstrip("/") + "/" if prefix else ""
    n = 0
    for blob in storage.Client().list_blobs(bucket_name, prefix=prefix):
        rel = blob.name[len(prefix):]
        if not rel or rel.endswith("/"):
            continue
        out = dest / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        blob.download_to_filename(str(out))
        n += 1
    return n


def desde_hf(uri: str, dest: Path) -> int:
    from huggingface_hub import snapshot_download

    repo = uri[len("hf://datasets/"):]
    repo, _, rev = repo.partition("@")
    snapshot_download(repo, repo_type="dataset", revision=rev or None, local_dir=str(dest),
                      allow_patterns=["manifest.json", "imagenes/*"])
    return sum(1 for p in dest.rglob("*") if p.is_file() and ".cache" not in p.parts)


def desde_local(src: str, dest: Path) -> int:
    src_p = Path(src)
    if src_p.resolve() == dest.resolve():
        return sum(1 for p in dest.rglob("*") if p.is_file())
    shutil.copytree(src_p, dest, dirs_exist_ok=True)
    return sum(1 for p in src_p.rglob("*") if p.is_file())


def validar(dest: Path) -> dict:
    """El manifest debe existir y todas sus imágenes también."""
    manifest = dest / "manifest.json"
    if not manifest.exists():
        sys.exit(f"No se encontró {manifest}")
    m = json.loads(manifest.read_text(encoding="utf-8"))
    faltan = [c["imagen"] for c in m["casos"] if not (dest / c["imagen"]).exists()]
    if faltan:
        sys.exit(f"Faltan imágenes del manifest: {faltan}")
    return m


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--origen", default=os.getenv("TEST_DATA_URI"), help="gs://..., hf://datasets/... o carpeta")
    ap.add_argument("--dir", default="test_data", help="carpeta destino")
    a = ap.parse_args()
    if not a.origen:
        sys.exit("Falta el origen de los datos de prueba: usa --origen o la variable TEST_DATA_URI")

    dest = Path(a.dir)
    dest.mkdir(parents=True, exist_ok=True)
    if a.origen.startswith("gs://"):
        n = desde_gcs(a.origen, dest)
    elif a.origen.startswith("hf://datasets/"):
        n = desde_hf(a.origen, dest)
    else:
        n = desde_local(a.origen, dest)
    m = validar(dest)
    print(f"{n} archivos descargados de {a.origen} en {dest} · {len(m['casos'])} casos de prueba")


if __name__ == "__main__":
    main()
