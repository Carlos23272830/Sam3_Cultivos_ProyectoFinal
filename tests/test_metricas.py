"""Prueba 2 de la rúbrica: no hay un cambio significativo en la métrica con el modelo actual.

Para cada imagen satelital del manifest (datos de prueba del bucket) se corre el análisis y se
compara con su línea base: cobertura de parcelas, distribución vigorosa/moderada/suelo, VARI
medio y número de parcelas. Las tolerancias están en tests/umbrales.json.

Los casos con "caso_dificil": true (p. ej. la vista oblicua del pueblo) se reportan pero no
hacen fallar el pipeline. Además, la cobertura media de los casos normales debe superar un piso.

Al terminar se escribe reportes/metricas.md y reportes/metricas.json con la comparación completa.
"""
import json
from pathlib import Path

import pytest

from app.metricas import analizar_caso, comparar

pytestmark = pytest.mark.modelo
REPORTES = Path(__file__).resolve().parent.parent / "reportes"


def _casos():
    from conftest import DATA_DIR

    p = DATA_DIR / "manifest.json"
    if not p.exists():
        return ["(sin datos de prueba)"]
    return [c["imagen"] for c in json.loads(p.read_text(encoding="utf-8"))["casos"]]


@pytest.fixture(scope="module")
def resultados(modelo_real, manifest, umbrales):
    """Corre todos los casos una sola vez y escribe el reporte."""
    import time

    from conftest import DATA_DIR

    out = {}
    for caso in manifest["casos"]:
        t0 = time.perf_counter()
        actual = analizar_caso(modelo_real, DATA_DIR, caso)
        out[caso["imagen"]] = {
            "actual": actual,
            "linea_base": caso["linea_base"],
            "errores": comparar(actual, caso["linea_base"], umbrales["tolerancia"]),
            "caso_dificil": caso.get("caso_dificil", False),
            "segundos": round(time.perf_counter() - t0, 1),
        }
    _escribir_reporte(out, modelo_real.version, umbrales)
    return out


def _escribir_reporte(out, version, umbrales):
    REPORTES.mkdir(exist_ok=True)
    (REPORTES / "metricas.json").write_text(json.dumps({"modelo": version, "casos": out}, ensure_ascii=False, indent=2),
                                            encoding="utf-8")
    filas = []
    for img, r in out.items():
        a, b = r["actual"], r["linea_base"]
        estado = "✅" if not r["errores"] else ("⚠️ difícil" if r["caso_dificil"] else "❌")
        filas.append(
            f"| {Path(img).stem} | {estado} | {a['parcelas']} ({b['parcelas']}) "
            f"| {a['cobertura_pct']} ({b['cobertura_pct']}) | {a['vigorosa_pct']} ({b['vigorosa_pct']}) "
            f"| {a['moderada_pct']} ({b['moderada_pct']}) "
            f"| {a['suelo_pct']} ({b['suelo_pct']}) | {r['segundos']} |"
        )
    md = [
        f"### Métricas del modelo `{version}` contra la línea base",
        "",
        "Valor actual (línea base). Tolerancias: " + ", ".join(f"{k} ±{v}" for k, v in umbrales["tolerancia"].items()),
        "",
        "| Imagen | Estado | Parcelas | Cobertura % | Vigorosa % | Moderada % | Suelo % | Segundos |",
        "|---|---|---|---|---|---|---|---|",
        *filas,
    ]
    errores = [f"- **{Path(i).stem}**: {e}" for i, r in out.items() for e in r["errores"]]
    if errores:
        md += ["", "Diferencias fuera de tolerancia:", *errores]
    (REPORTES / "metricas.md").write_text("\n".join(md) + "\n", encoding="utf-8")


@pytest.mark.parametrize("imagen", _casos())
def test_sin_cambio_significativo(resultados, imagen):
    r = resultados[imagen]
    if r["errores"] and r["caso_dificil"]:
        pytest.xfail("caso difícil fuera de tolerancia (se reporta, no bloquea): " + "; ".join(r["errores"]))
    assert not r["errores"], "Cambio significativo respecto a la línea base:\n" + "\n".join(r["errores"])


def test_cobertura_media_minima(resultados, umbrales):
    normales = [r["actual"]["cobertura_pct"] for r in resultados.values() if not r["caso_dificil"]]
    media = sum(normales) / len(normales)
    piso = umbrales["cobertura_media_minima"]
    assert media >= piso, f"Cobertura media {media:.1f}% < {piso}% en los casos normales"
