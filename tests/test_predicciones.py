"""Cada llamada al endpoint de predicción agrega una línea al archivo de predicciones del entorno."""
import json

import pytest
from conftest import imagen_png

from app import predicciones


def analizar(client, nombre="campo.png", color=(40, 160, 60)):
    info = client.post("/images", params={"encode": "false"},
                       files={"file": (nombre, imagen_png(color=color), "image/png")}).json()
    r = client.post("/analyze/satellite", json={"image_id": info["image_id"], "tiles": 1})
    assert r.status_code == 200, r.text
    return r.json()


def lineas(entorno, env="test"):
    p = entorno / "predicciones" / f"predicciones_{env}.txt"
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []


def test_una_linea_por_llamada(client, entorno):
    assert lineas(entorno) == []
    analizar(client, "a.png")
    analizar(client, "b.png", color=(50, 170, 70))
    analizar(client, "b.png", color=(50, 170, 70))  # repetir la misma imagen también se registra
    regs = lineas(entorno)
    assert len(regs) == 3
    assert [r["imagen"]["nombre"] for r in regs] == ["a.png", "b.png", "b.png"]
    r = regs[0]
    assert r["entorno"] == "test"
    assert r["endpoint"] == "/analyze/satellite"
    assert r["modelo"] == "fake/modelo@test:fake"
    assert r["prediccion"]["parcelas"] == 4
    assert {"cobertura_pct", "vigorosa_pct", "moderada_pct", "suelo_pct"} <= set(r["prediccion"])
    assert r["params"]["tiles"] == 1


@pytest.mark.parametrize("env", ["dev", "prod"])
def test_archivo_por_entorno(client, entorno, monkeypatch, env):
    monkeypatch.setenv("APP_ENV", env)
    analizar(client)
    assert len(lineas(entorno, env)) == 1
    assert lineas(entorno, "test") == []
    assert predicciones.nombre_archivo() == f"predicciones_{env}.txt"


def test_reporte(client, entorno):
    vacio = client.get("/predicciones").json()
    assert vacio["total"] == 0 and vacio["ultimas"] == []
    analizar(client, "a.png")
    analizar(client, "b.png", color=(60, 150, 50))
    d = client.get("/predicciones", params={"ultimas": 1}).json()
    assert d["total"] == 2
    assert len(d["ultimas"]) == 1 and d["ultimas"][0]["imagen"]["nombre"] == "b.png"  # la más reciente primero
    assert d["promedios"]["parcelas"] == 4
    txt = client.get("/predicciones.txt")
    assert txt.status_code == 200 and len(txt.text.splitlines()) == 2
    assert "predicciones_test.txt" in txt.headers["content-disposition"]


def test_lineas_corruptas_se_ignoran(client, entorno):
    analizar(client)
    with open(entorno / "predicciones" / "predicciones_test.txt", "a", encoding="utf-8") as f:
        f.write("esto no es json\n\n")
    analizar(client)
    assert client.get("/predicciones").json()["total"] == 2


def test_falla_del_registro_no_rompe_la_prediccion(client, monkeypatch):
    def roto(*a, **k):
        raise OSError("bucket no disponible")

    monkeypatch.setattr(predicciones, "_append_local", roto)
    d = analizar(client)
    assert d["summary"]["parcelas"] == 4
    assert d["prediccion_registrada"] is False


def test_destino_gcs(monkeypatch):
    monkeypatch.setenv("APP_ENV", "prod")
    monkeypatch.setenv("PREDICCIONES_URI", "gs://mi-bucket/predicciones/")
    assert predicciones.destino() == "gs://mi-bucket/predicciones/predicciones_prod.txt"
    assert predicciones._split_gs(predicciones.destino()) == ("mi-bucket", "predicciones/predicciones_prod.txt")
