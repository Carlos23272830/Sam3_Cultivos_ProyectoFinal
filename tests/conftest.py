"""Fixtures compartidas.

- Pruebas rápidas (sin marca): usan un modelo falso, corren en cualquier lado en segundos.
- Pruebas con la marca `modelo`: usan SAM 3 real (SAM3_MODEL_DIR) y los datos de prueba
  descargados del bucket (TEST_DATA_DIR). Si faltan se omiten, salvo con
  SAM3_TESTS_REQUIRE_MODEL=1 (el pipeline lo activa): ahí fallan, para que la etapa test
  nunca pase sin haber probado el modelo.
"""
from __future__ import annotations

import io
import json
import os
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from app.sam3 import Detection

ROOT = Path(__file__).resolve().parent.parent
MODEL_DIR = Path(os.getenv("SAM3_MODEL_DIR", ROOT / "models"))
DATA_DIR = Path(os.getenv("TEST_DATA_DIR", ROOT / "test_data"))
REQUIRE = os.getenv("SAM3_TESTS_REQUIRE_MODEL") == "1"


def falta(msg: str):
    if REQUIRE:
        pytest.fail(msg + " (SAM3_TESTS_REQUIRE_MODEL=1)")
    pytest.skip(msg)


# ---------------------------------------------------------------- modelo falso
class FakeSam3:
    """Imita la interfaz de Sam3: cada tesela tiene 4 'parcelas' rectangulares."""

    variant = "fake"
    version = "fake/modelo@test:fake"
    device = "cpu"

    def __init__(self):
        self.encoded: list[str] = []
        self.image_provider = None

    def encode_image(self, image_id: str, image) -> float:
        self.encoded.append(image_id)
        return 0.0

    def segment(self, image_id, prompt, size, threshold=0.5, mask_threshold=0.5, max_detections=50):
        w, h = size
        out = []
        for k, (fx0, fy0) in enumerate([(0.05, 0.05), (0.55, 0.05), (0.05, 0.55), (0.55, 0.55)]):
            x0, y0, x1, y1 = int(fx0 * w), int(fy0 * h), int((fx0 + 0.4) * w), int((fy0 + 0.4) * h)
            m = np.zeros((h, w), dtype=bool)
            m[y0:y1, x0:x1] = True
            out.append(Detection(score=0.9 - 0.1 * k, box=[x0, y0, x1, y1], mask=m))
        return [d for d in out if d.score > threshold][:max_detections]


def imagen_png(w: int = 120, h: int = 90, color=(40, 160, 60)) -> bytes:
    """Imagen sintética: mitad verde (vegetación) y mitad marrón (suelo)."""
    a = np.zeros((h, w, 3), dtype=np.uint8)
    a[:, : w // 2] = color
    a[:, w // 2:] = (150, 110, 70)
    buf = io.BytesIO()
    Image.fromarray(a).save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture
def entorno(tmp_path, monkeypatch):
    """Predicciones e historial en una carpeta temporal, entorno 'test'."""
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("PREDICCIONES_URI", str(tmp_path / "predicciones"))
    monkeypatch.setenv("SAM3_DATA_DIR", str(tmp_path / "data"))
    return tmp_path


@pytest.fixture
def client(entorno, monkeypatch):
    from fastapi.testclient import TestClient

    import app.main as main

    fake = FakeSam3()
    monkeypatch.setattr(main, "from_env", lambda: fake)
    main.state["images"].clear()
    main.state["names"].clear()
    with TestClient(main.app) as c:
        c.fake = fake
        yield c
    main.state["model"] = None


# ---------------------------------------------------------------- modelo real y datos de prueba
@pytest.fixture(scope="session")
def modelo_real():
    from app.sam3 import COMPONENTS, Sam3, _suffix, model_version

    variant = os.getenv("SAM3_VARIANT", "q4")
    files = [MODEL_DIR / "onnx" / f"{c}{_suffix(variant)}.onnx" for c in COMPONENTS] + [MODEL_DIR / "tokenizer.json"]
    if not all(f.exists() for f in files):
        falta(f"No está el modelo en {MODEL_DIR}: corre scripts/descargar_modelo.py")
    m = Sam3(MODEL_DIR, variant=variant, threads=int(os.getenv("SAM3_THREADS", "0")), cache_size=4)
    m.version = model_version(variant)
    return m


@pytest.fixture(scope="session")
def manifest():
    path = DATA_DIR / "manifest.json"
    if not path.exists():
        falta(f"No están los datos de prueba en {DATA_DIR}: corre scripts/descargar_datos_prueba.py")
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture(scope="session")
def umbrales():
    return json.loads((Path(__file__).parent / "umbrales.json").read_text(encoding="utf-8"))
