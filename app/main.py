from __future__ import annotations

import base64
import hashlib
import io
import json
import logging
import time
from collections import OrderedDict
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image
from pydantic import BaseModel, Field

from . import history, predicciones, satellite
from .sam3 import Sam3, from_env
from .satellite import SatParams

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("app")

MAX_UPLOAD = 25 * 1024 * 1024
MAX_IMAGES = 6  # imágenes en memoria (para color, mosaico y recodificar)
STATIC = Path(__file__).resolve().parent.parent / "static"

# images[id] = (imagen procesada, escala original/procesada); names[id] = nombre del archivo subido
state: dict = {"model": None, "images": OrderedDict(), "names": {}}


def get_image(image_id: str) -> Image.Image | None:
    entry = state["images"].get(image_id)
    return entry[0] if entry else None


@asynccontextmanager
async def lifespan(_: FastAPI):
    t0 = time.perf_counter()
    m = from_env()
    m.image_provider = get_image
    state["model"] = m
    log.info("Modelo listo en %.1fs · historial en %s (persistente=%s)", time.perf_counter() - t0,
             history.root(), history.is_persistent())
    yield


app = FastAPI(title="SAM 3 · Cultivos (satelital)", lifespan=lifespan)


def model() -> Sam3:
    if state["model"] is None:
        raise HTTPException(503, "El modelo todavía se está cargando")
    return state["model"]


def image_or_404(image_id: str) -> tuple[Image.Image, float]:
    entry = state["images"].get(image_id)
    if entry is None:
        raise HTTPException(404, "Imagen no encontrada en esta instancia; súbela de nuevo")
    state["images"].move_to_end(image_id)
    return entry


def png_b64(img: Image.Image) -> str:
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return base64.b64encode(buf.getvalue()).decode()


@app.get("/health")
def health():
    m = state["model"]
    return {
        "ready": m is not None,
        "variant": m.variant if m else None,
        "modelo": m.version if m else None,
        "device": m.device if m else None,
        "entorno": predicciones.entorno(),
        "predicciones": predicciones.destino(),
        "history_persistent": history.is_persistent(),
    }


@app.post("/images")
def upload_image(file: UploadFile = File(...), encode: bool = True):
    """Sube una imagen. encode=false solo la guarda (el análisis satelital codifica por teselas)."""
    data = file.file.read(MAX_UPLOAD + 1)
    if len(data) > MAX_UPLOAD:
        raise HTTPException(413, "Imagen demasiado grande (máx 25 MB)")
    try:
        img, scale = satellite.load_image(data)
    except Exception:
        raise HTTPException(400, "No es una imagen válida")
    orig_w = round(img.size[0] * scale)
    image_id = hashlib.sha1(data).hexdigest()[:16]
    state["images"][image_id] = (img, scale)
    state["images"].move_to_end(image_id)
    state["names"][image_id] = (file.filename or "")[:200]
    while len(state["images"]) > MAX_IMAGES:
        old_id, _ = state["images"].popitem(last=False)
        state["names"].pop(old_id, None)
    secs = model().encode_image(image_id, img) if encode else 0.0
    return {"image_id": image_id, "width": img.size[0], "height": img.size[1],
            "original_width": orig_w, "encode_seconds": round(secs, 2)}


# ---------------- Satelital (parcelas) ----------------
class SatRequest(BaseModel):
    image_id: str
    prompts: list[str] | None = Field(None, max_length=8)
    tiles: int = Field(2, ge=1, le=4)
    threshold: float = Field(0.1, ge=0.02, le=0.95)
    min_area_pct: float = Field(0.02, ge=0.0, le=10.0)
    max_area_pct: float = Field(20.0, ge=1.0, le=100.0)
    hue_green: float = Field(65.0, ge=40.0, le=120.0)
    vigor_min: float = Field(0.6, ge=0.0, le=1.0)
    bare_max: float = Field(0.25, ge=0.0, le=1.0)
    meters_per_pixel: float | None = Field(None, gt=0, le=1000)


@app.post("/analyze/satellite")
def analyze_satellite(req: SatRequest):
    m = model()
    img, scale = image_or_404(req.image_id)
    p = SatParams(
        tiles=req.tiles, threshold=req.threshold, min_area_pct=req.min_area_pct, max_area_pct=req.max_area_pct,
        hue_green=req.hue_green, vigor_min=req.vigor_min, bare_max=min(req.bare_max, req.vigor_min),
        meters_per_pixel=req.meters_per_pixel,
    )
    if req.prompts:
        p.prompts = [x.strip() for x in req.prompts if x.strip()] or p.prompts
    t0 = time.perf_counter()
    res = satellite.analyze(m, req.image_id, img, p, scale=scale)
    res["overlay_png"] = png_b64(res.pop("overlay"))
    res["labels_png"] = png_b64(res.pop("labels"))
    res["seconds"] = round(time.perf_counter() - t0, 2)

    # Cada llamada deja una línea en predicciones_<entorno>.txt (monitoreo)
    imagen = {"id": req.image_id, "nombre": state["names"].get(req.image_id, ""),
              "ancho": img.size[0], "alto": img.size[1]}
    entry = predicciones.registro("/analyze/satellite", m.version, imagen, res["params"], res["summary"],
                                  res["seconds"])
    entry["parcelas_en_cache"] = res["parcelas_en_cache"]
    res["prediccion_registrada"] = predicciones.guardar(entry)
    return res


# ---------------- Reporte de predicciones ----------------
@app.get("/predicciones")
def predicciones_reporte(ultimas: int = Query(20, ge=1, le=500)):
    """Resumen del archivo de predicciones de este entorno y sus últimas líneas."""
    try:
        regs = predicciones.leer()
    except Exception as e:
        log.exception("No se pudo leer el archivo de predicciones")
        raise HTTPException(502, f"No se pudo leer el archivo de predicciones: {e}")
    return {**predicciones.resumen(regs), "ultimas": regs[-ultimas:][::-1]}


@app.get("/predicciones.txt")
def predicciones_txt():
    """El archivo de predicciones tal cual (una línea JSON por predicción)."""
    try:
        texto = predicciones.leer_texto()
    except Exception as e:
        raise HTTPException(502, f"No se pudo leer el archivo de predicciones: {e}")
    return PlainTextResponse(texto, headers={
        "Content-Disposition": f'attachment; filename="{predicciones.nombre_archivo()}"'})


# ---------------- Historial ----------------
@app.get("/history")
def history_list(kind: str | None = None):
    return {"items": history.list_items(kind), "persistent": history.is_persistent()}


@app.post("/history")
def history_save(
    kind: str = Form(...),
    name: str = Form(""),
    captured_at: str = Form(""),
    note: str = Form(""),
    params: str = Form("{}"),
    summary: str = Form("{}"),
    results: str = Form("{}"),
    original: UploadFile = File(...),
    overlay: UploadFile = File(...),
):
    try:
        item = history.save(
            kind, name, captured_at or None, note, json.loads(params), json.loads(summary), json.loads(results),
            original.file.read(MAX_UPLOAD + 1), overlay.file.read(MAX_UPLOAD + 1),
        )
    except (ValueError, json.JSONDecodeError) as e:
        raise HTTPException(400, str(e))
    except OSError:
        raise HTTPException(400, "Imagen u overlay inválidos")
    return item


@app.get("/history/{item_id}")
def history_get(item_id: str):
    try:
        return history.get(item_id)
    except (KeyError, FileNotFoundError):
        raise HTTPException(404, "No existe en el historial")


@app.get("/history/{item_id}/{name}")
def history_file(item_id: str, name: str):
    try:
        return FileResponse(history.file_path(item_id, name), headers={"Cache-Control": "max-age=86400"})
    except (KeyError, FileNotFoundError):
        raise HTTPException(404, "Archivo no encontrado")


@app.delete("/history/{item_id}")
def history_delete(item_id: str):
    try:
        history.delete(item_id)
    except (KeyError, FileNotFoundError):
        raise HTTPException(404, "No existe en el historial")
    return {"deleted": item_id}


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")
