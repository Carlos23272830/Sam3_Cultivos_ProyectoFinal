"""Métricas del análisis satelital y comparación contra una línea base.

La prueba de regresión del pipeline (tests/test_metricas.py) usa estas funciones para decidir
si un modelo nuevo cambió de forma significativa el resultado sobre las imágenes de prueba.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

CLAVES = ("parcelas", "cobertura_pct", "vigorosa_pct", "moderada_pct", "suelo_pct", "vari_medio")


def metricas(summary: dict) -> dict:
    """Aplana el 'summary' de satellite.analyze() a las métricas que se comparan."""
    por_clase = summary.get("por_clase", {})
    return {
        "parcelas": summary.get("parcelas"),
        "cobertura_pct": summary.get("cobertura_pct"),
        "vigorosa_pct": por_clase.get("vigorosa", {}).get("area_pct"),
        "moderada_pct": por_clase.get("moderada", {}).get("area_pct"),
        "suelo_pct": por_clase.get("suelo", {}).get("area_pct"),
        "vari_medio": summary.get("vari_medio"),
    }


def comparar(actual: dict, base: dict, tol: dict) -> list[str]:
    """Lista de diferencias que superan la tolerancia (vacía = sin cambio significativo).

    tol:
      cobertura_pct, vigorosa_pct, moderada_pct, suelo_pct  -> diferencia absoluta máxima (puntos %)
      vari_medio                                            -> diferencia absoluta máxima
      parcelas_rel                                          -> diferencia relativa máxima (0.2 = ±20%)
    """
    errores = []
    for k in ("cobertura_pct", "vigorosa_pct", "moderada_pct", "suelo_pct", "vari_medio"):
        if k not in tol or base.get(k) is None:
            continue
        a = actual.get(k)
        if a is None:
            errores.append(f"{k}: sin valor (línea base {base[k]})")
            continue
        if abs(a - base[k]) > tol[k]:
            errores.append(f"{k}: {a} vs línea base {base[k]} (diferencia {abs(a - base[k]):.2f} > {tol[k]})")
    if "parcelas_rel" in tol and base.get("parcelas"):
        a, b = actual.get("parcelas") or 0, base["parcelas"]
        rel = abs(a - b) / b
        if rel > tol["parcelas_rel"]:
            errores.append(f"parcelas: {a} vs línea base {b} (diferencia {rel:.0%} > {tol['parcelas_rel']:.0%})")
    return errores


# ---------------------------------------------------------------- casos de prueba (manifest.json)
def cargar_manifest(data_dir: Path) -> dict:
    return json.loads((Path(data_dir) / "manifest.json").read_text(encoding="utf-8"))


def analizar_caso(model, data_dir: Path, caso: dict) -> dict:
    """Corre el análisis satelital de un caso del manifest igual que la API y devuelve sus métricas."""
    from . import satellite

    data = (Path(data_dir) / caso["imagen"]).read_bytes()
    img, scale = satellite.load_image(data)
    image_id = hashlib.sha1(data).hexdigest()[:16]
    p = satellite.SatParams(**caso["params"])
    p.bare_max = min(p.bare_max, p.vigor_min)
    res = satellite.analyze(model, image_id, img, p, scale=scale)
    return metricas(res["summary"])
