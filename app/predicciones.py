"""Registro de predicciones: cada análisis agrega una línea a predicciones_<entorno>.txt.

- APP_ENV           dev | prod | local  -> nombre del archivo (predicciones_dev.txt, ...)
- PREDICCIONES_URI  dónde se guarda:
    gs://bucket/carpeta   bucket de Cloud Storage (Cloud Run)
    /ruta/local           carpeta local (desarrollo y pruebas)

Cada línea es un JSON (fecha, entorno, modelo, imagen, parámetros y resumen del resultado),
así el archivo se puede leer después con pandas: pd.read_json(ruta, lines=True).

Los objetos de Cloud Storage no se pueden editar: para agregar una línea se sube la línea como
objeto temporal y se une al archivo con compose(), con precondición de generación para que dos
peticiones a la vez no se pisen (si chocan, se reintenta).
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

log = logging.getLogger("predicciones")


def entorno() -> str:
    return os.getenv("APP_ENV", "local")


def nombre_archivo() -> str:
    return f"predicciones_{entorno()}.txt"


def destino() -> str:
    base = os.getenv("PREDICCIONES_URI") or str(Path(os.getenv("SAM3_DATA_DIR", "/data")) / "predicciones")
    return base.rstrip("/") + "/" + nombre_archivo()


def registro(
    endpoint: str, modelo: str, imagen: dict, params: dict, resumen: dict, segundos: float
) -> dict:
    """Arma la línea a guardar (sin las máscaras ni las parcelas: solo lo necesario para monitorear)."""
    por_clase = resumen.get("por_clase", {})
    return {
        "fecha": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "entorno": entorno(),
        "endpoint": endpoint,
        "modelo": modelo,
        "imagen": imagen,
        "params": params,
        "prediccion": {
            "parcelas": resumen.get("parcelas"),
            "cobertura_pct": resumen.get("cobertura_pct"),
            "vigorosa_pct": por_clase.get("vigorosa", {}).get("area_pct"),
            "moderada_pct": por_clase.get("moderada", {}).get("area_pct"),
            "suelo_pct": por_clase.get("suelo", {}).get("area_pct"),
            "vari_medio": resumen.get("vari_medio"),
            "area_total_ha": resumen.get("area_total_ha"),
        },
        "segundos": segundos,
    }


# ---------------------------------------------------------------- almacenamiento
_lock = threading.Lock()


def _split_gs(uri: str) -> tuple[str, str]:
    bucket, _, name = uri[len("gs://"):].partition("/")
    return bucket, name


def _gcs_bucket(name: str):
    from google.cloud import storage  # solo se importa si se usa un bucket

    if not hasattr(_gcs_bucket, "client"):
        _gcs_bucket.client = storage.Client()
    return _gcs_bucket.client.bucket(name)


def _append_gcs(uri: str, line: str, intentos: int = 8) -> None:
    from google.api_core.exceptions import NotFound, PreconditionFailed

    bucket_name, name = _split_gs(uri)
    bucket = _gcs_bucket(bucket_name)
    blob = bucket.blob(name)
    for i in range(intentos):
        try:
            blob.reload()
            gen = blob.generation
        except NotFound:
            gen = 0
        try:
            if gen == 0:  # primer registro: crea el archivo solo si sigue sin existir
                blob.upload_from_string(line, content_type="text/plain; charset=utf-8", if_generation_match=0)
                return
            tmp = bucket.blob(f"{name}.tmp-{uuid.uuid4().hex}")
            tmp.upload_from_string(line, content_type="text/plain; charset=utf-8")
            try:
                blob.content_type = "text/plain; charset=utf-8"
                blob.compose([bucket.blob(name), tmp], if_generation_match=gen)
                return
            finally:
                tmp.delete()
        except PreconditionFailed:
            time.sleep(0.05 * (2 ** i))  # otra petición escribió primero: reintenta
    raise RuntimeError(f"No se pudo agregar la línea a {uri} tras {intentos} intentos")


def _append_local(path: str, line: str) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with _lock, p.open("a", encoding="utf-8") as f:
        f.write(line)


def guardar(entry: dict) -> bool:
    """Agrega la línea. Devuelve False si falla (la predicción no debe fallar por el registro)."""
    uri = destino()
    line = json.dumps(entry, ensure_ascii=False) + "\n"
    try:
        if uri.startswith("gs://"):
            _append_gcs(uri, line)
        else:
            _append_local(uri, line)
        return True
    except Exception:
        log.exception("No se pudo registrar la predicción en %s", uri)
        return False


def leer_texto() -> str:
    """Contenido completo del archivo de predicciones ("" si todavía no existe)."""
    uri = destino()
    if uri.startswith("gs://"):
        from google.api_core.exceptions import NotFound

        bucket_name, name = _split_gs(uri)
        try:
            return _gcs_bucket(bucket_name).blob(name).download_as_text(encoding="utf-8")
        except NotFound:
            return ""
    p = Path(uri)
    return p.read_text(encoding="utf-8") if p.exists() else ""


def leer(ultimas: int | None = None) -> list[dict]:
    """Registros del archivo (los más recientes al final). Ignora líneas corruptas."""
    out = []
    for line in leer_texto().splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out[-ultimas:] if ultimas else out


def resumen(registros: list[dict]) -> dict:
    """Totales para el reporte: número de predicciones, última fecha y promedios."""
    n = len(registros)

    def prom(k: str):
        vals = [r["prediccion"][k] for r in registros if r.get("prediccion", {}).get(k) is not None]
        return round(sum(vals) / len(vals), 1) if vals else None

    return {
        "entorno": entorno(),
        "archivo": destino(),
        "total": n,
        "ultima_fecha": registros[-1]["fecha"] if n else None,
        "promedios": {k: prom(k) for k in ("parcelas", "cobertura_pct", "vigorosa_pct", "moderada_pct", "suelo_pct")},
    }
