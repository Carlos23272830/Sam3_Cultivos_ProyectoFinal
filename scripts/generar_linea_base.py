"""Recalcula la línea base de cada caso de prueba y la escribe en manifest.json.

Úsalo cuando se acepte un modelo nuevo como referencia, o para pasar la línea base
(medida en GPU) a los parámetros que use el pipeline. Luego hay que volver a subir el
manifest al bucket de datos de prueba.

Dos formas de correrlo:

    # con el modelo local (lento en CPU)
    python scripts/generar_linea_base.py --datos test_data --modelo models

    # contra un endpoint desplegado (rápido si tiene GPU). Ojo: esas llamadas también
    # quedan en el archivo de predicciones de ese entorno.
    python scripts/generar_linea_base.py --datos test_data --url https://sam3-cultivos-dev-xxxx.run.app

    # --tiles 1 cambia el mosaico de todos los casos antes de medir (pipeline más rápido)
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import metricas  # noqa: E402


def medir_local(model_dir: str, data_dir: Path, caso: dict) -> dict:
    if not hasattr(medir_local, "model"):
        from app.sam3 import Sam3, model_version

        variant = os.getenv("SAM3_VARIANT", "q4")
        medir_local.model = Sam3(Path(model_dir), variant=variant)
        medir_local.version = model_version(variant)
    return metricas.analizar_caso(medir_local.model, data_dir, caso)


def medir_url(url: str, data_dir: Path, caso: dict) -> dict:
    import httpx

    path = data_dir / caso["imagen"]
    with httpx.Client(base_url=url.rstrip("/"), timeout=900) as c:
        r = c.post("/images", params={"encode": "false"}, files={"file": (path.name, path.read_bytes())})
        r.raise_for_status()
        r = c.post("/analyze/satellite", json={"image_id": r.json()["image_id"], **caso["params"]})
        r.raise_for_status()
        medir_url.version = c.get("/health").json().get("modelo")
        return metricas.metricas(r.json()["summary"])


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--datos", default="test_data", help="carpeta con manifest.json e imagenes/")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--modelo", default=os.getenv("SAM3_MODEL_DIR", "models"), help="carpeta del modelo local")
    g.add_argument("--url", help="URL de un endpoint desplegado")
    ap.add_argument("--tiles", type=int, choices=[1, 2, 3, 4], help="cambia el mosaico de todos los casos")
    a = ap.parse_args()

    data_dir = Path(a.datos)
    manifest = metricas.cargar_manifest(data_dir)
    for caso in manifest["casos"]:
        if a.tiles:
            caso["params"]["tiles"] = a.tiles
        m = medir_url(a.url, data_dir, caso) if a.url else medir_local(a.modelo, data_dir, caso)
        print(f"{caso['imagen']}: {m}  (antes: {caso.get('linea_base')})")
        caso["linea_base"] = m

    fuente = medir_url.version if a.url else medir_local.version
    origen = f"endpoint {a.url}" if a.url else "modelo local"
    manifest["fuente"] = f"generar_linea_base.py · {fuente} · {origen} · {date.today()}"
    (data_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Línea base actualizada en {data_dir / 'manifest.json'}. Súbela de nuevo al bucket de datos de prueba.")


if __name__ == "__main__":
    main()
