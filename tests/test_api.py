"""Pruebas rápidas de la API con un modelo falso (no necesitan el modelo real)."""
from conftest import imagen_png


def subir(client, nombre="campo.png", data=None):
    r = client.post("/images", params={"encode": "false"}, files={"file": (nombre, data or imagen_png(), "image/png")})
    assert r.status_code == 200, r.text
    return r.json()


def test_health(client):
    r = client.get("/health").json()
    assert r["ready"] is True
    assert r["modelo"] == "fake/modelo@test:fake"
    assert r["entorno"] == "test"
    assert r["predicciones"].endswith("predicciones_test.txt")


def test_subir_imagen(client):
    info = subir(client)
    assert info["width"] == 120 and info["height"] == 90
    assert len(info["image_id"]) == 16


def test_imagen_invalida(client):
    r = client.post("/images", files={"file": ("x.png", b"no es una imagen", "image/png")})
    assert r.status_code == 400


def test_analisis_satelital(client):
    info = subir(client)
    r = client.post("/analyze/satellite", json={"image_id": info["image_id"], "tiles": 1})
    assert r.status_code == 200, r.text
    d = r.json()
    s = d["summary"]
    assert s["parcelas"] == 4
    assert 0 < s["cobertura_pct"] <= 100
    assert set(s["por_clase"]) == {"vigorosa", "moderada", "suelo"}
    total = sum(q["area_pct"] for q in s["por_clase"].values())
    assert abs(total - 100) < 0.5
    assert d["overlay_png"] and d["labels_png"]
    assert d["prediccion_registrada"] is True


def test_imagen_desconocida(client):
    r = client.post("/analyze/satellite", json={"image_id": "no-existe"})
    assert r.status_code == 404


def test_parametros_fuera_de_rango(client):
    info = subir(client)
    r = client.post("/analyze/satellite", json={"image_id": info["image_id"], "tiles": 9})
    assert r.status_code == 422


def test_solo_pestana_satelital(client):
    html = client.get("/").text
    assert 'data-tab="satelital"' in html and 'data-tab="reporte"' in html
    assert 'data-tab="salud"' not in html and 'data-tab="deteccion"' not in html
    assert client.post("/analyze/crops", json={}).status_code in (404, 405)
