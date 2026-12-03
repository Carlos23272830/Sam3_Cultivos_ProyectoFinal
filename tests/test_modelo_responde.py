"""Prueba 1 de la rúbrica: el modelo responde con datos de entrada definidos.

Entrada fija: la primera imagen del manifest de datos de prueba (descargada del bucket) y el
prompt "field". Se revisa que cada parte del modelo (encoder de imagen, encoder de texto y
decoder) devuelva salidas con la forma y el rango esperados, y que el análisis satelital
completo produzca parcelas.
"""
import numpy as np
import pytest

from app import satellite
from app.metricas import analizar_caso
from app.sam3 import IMAGE_SIZE, TEXT_LEN

pytestmark = pytest.mark.modelo


@pytest.fixture(scope="module")
def entrada(manifest):
    from conftest import DATA_DIR

    caso = manifest["casos"][0]
    data = (DATA_DIR / caso["imagen"]).read_bytes()
    img, _ = satellite.load_image(data)
    return caso, img


def test_preprocesado(entrada):
    _, img = entrada
    x = satellite.Sam3.preprocess(img)
    assert x.shape == (1, 3, IMAGE_SIZE, IMAGE_SIZE)
    assert x.dtype == np.float32
    assert -1.0 <= x.min() and x.max() <= 1.0


def test_encoder_de_imagen(modelo_real, entrada):
    _, img = entrada
    secs = modelo_real.encode_image("prueba-entrada", img)
    fpn = modelo_real._img_cache["prueba-entrada"]
    assert len(fpn) == 3, "el vision encoder debe devolver 3 niveles FPN"
    for f in fpn:
        assert f.ndim == 4 and f.shape[0] == 1
        assert np.isfinite(f).all()
    print(f"vision encoder: {secs:.1f} s en {modelo_real.device}")


def test_encoder_de_texto(modelo_real):
    feats, mask = modelo_real.encode_text("field")
    assert feats.shape == (1, TEXT_LEN, 256)
    assert mask.shape == (1, TEXT_LEN) and mask.sum() >= 1
    assert np.isfinite(feats).all()


def test_decoder_detecta_campos(modelo_real, entrada):
    _, img = entrada
    modelo_real.encode_image("prueba-entrada", img)
    dets = modelo_real.segment("prueba-entrada", "field", img.size, threshold=0.1, max_detections=200)
    assert len(dets) > 0, "con 'field' sobre una imagen agrícola el modelo debe detectar algo"
    w, h = img.size
    for d in dets:
        assert 0.0 < d.score <= 1.0
        assert d.mask.shape == (h, w) and d.mask.dtype == bool and d.mask.any()
        x0, y0, x1, y1 = d.box
        assert 0 <= x0 <= x1 <= w and 0 <= y0 <= y1 <= h
    scores = [d.score for d in dets]
    assert scores == sorted(scores, reverse=True)


def test_analisis_satelital_completo(modelo_real, entrada):
    from conftest import DATA_DIR

    caso, _ = entrada
    m = analizar_caso(modelo_real, DATA_DIR, caso)
    assert m["parcelas"] > 0
    assert 0 < m["cobertura_pct"] <= 100
    total = m["vigorosa_pct"] + m["moderada_pct"] + m["suelo_pct"]
    assert abs(total - 100) < 0.5
    assert -1 <= m["vari_medio"] <= 1
