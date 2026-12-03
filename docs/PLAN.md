# Plan del proyecto final: despliegue automático de SAM 3 · Cultivos

## 1. Objetivo

Partimos de la app existente (FastAPI + SAM 3 en ONNX para salud de cultivos y segmentación).
Hay que construir un sistema que, con cada cambio en `dev` o `prod`, pruebe un modelo nuevo y lo
despliegue solo en el endpoint de esa rama.

### Decisiones tomadas durante el desarrollo (2026-12-03)

- **Modelo desde Hugging Face**, no desde un bucket propio. La referencia es `SAM3_REPO_ID` +
  `SAM3_REVISION` + `SAM3_VARIANT`. La fase 2 original (`app/storage.py`, `MODEL_URI`,
  `subir_modelo.py`) no se hizo.
- **Prototipo = pestaña Satelital.** Se quitaron Salud del cultivo y Detección. La predicción que
  se registra es el análisis de parcelas (`/analyze/satellite`), y se agregó la pestaña Reporte.
- El estado final y las instrucciones de despliegue están en el [README](../README.md).

## 2. Cómo se cumple cada punto de la rúbrica

| Requisito | Cómo se resuelve |
|---|---|
| Repo en GitHub con CI/CD en GitHub Actions | `.github/workflows/cicd.yml` |
| Ramas `dev` y `prod`, cada una con su endpoint | GitHub Environments `dev` y `prod`; un servicio de Cloud Run por rama (`sam3-cultivos-dev`, `sam3-cultivos-prod`) |
| Mínimo dos etapas: **test** y **build/promote** | jobs `test` → `build-promote` (más el extra `lint`) |
| Modelo ONNX que no está en el repo | `.gitignore` bloquea `*.onnx`; el código solo conoce la variable `MODEL_URI` (p. ej. `gs://<bucket>/models/sam3/v1`) |
| Test: datos de prueba desde un bucket | `scripts/descargar_datos_prueba.py` descarga `TEST_DATA_URI` al runner |
| Test: también se obtiene el modelo | `scripts/descargar_modelo.py` descarga `MODEL_URI` |
| Prueba 1: el modelo responde con entradas definidas | `tests/test_modelo_responde.py` |
| Prueba 2: no hay un cambio significativo en una métrica | `tests/test_metricas.py`: compara cada imagen satelital de prueba con su línea base; ver la sección 5.1 |
| Build: Dockerfile + app FastAPI | `Dockerfile` copia el modelo descargado del bucket (ya no de Hugging Face) |
| Build: subir el contenedor y actualizar el endpoint | push a Artifact Registry + `gcloud run deploy` del servicio de la rama |
| El pipeline corre en cada push a `dev` o `prod` | `on: push: branches: [dev, prod]` |
| Cada llamada agrega una línea a `predicciones_<rama>.txt` en un bucket | `app/predicciones.py` (escritura append en GCS) usado por los endpoints de predicción |

## 3. Arquitectura

```
GitHub (push dev/prod)
   └─ GitHub Actions
        ├─ lint           ruff
        ├─ test           descarga modelo + datos del bucket → pytest
        └─ build-promote  descarga modelo → docker build → Artifact Registry
                          → Cloud Run (sam3-cultivos-dev | sam3-cultivos-prod) → smoke test /health

Bucket (Cloud Storage)
   models/sam3/<versión>/onnx/*.onnx + tokenizer.json   ← "nuevo modelo" = nueva carpeta + cambiar MODEL_URI
   test-data/imagenes/sat_0*.png + test-data/manifest.json   (parámetros + línea base por imagen)
   predicciones/predicciones_dev.txt
   predicciones/predicciones_prod.txt
```

Las rutas aceptan `gs://...` y también carpetas locales, para poder correr todo en el PC sin nube.

## 4. Formato del archivo de predicciones

Una línea JSON por llamada (fácil de leer después con pandas):

```
{"ts": "2026-12-02T15:04:05Z", "env": "prod", "endpoint": "/analyze/crops", "model": "sam3/v1", "image_sha1": "...", "latency_ms": 1234, "resultado": {"veredicto": "saludable", "pct_sana": 81.2}}
```

Los objetos de GCS no se pueden editar. Para agregar una línea se sube la línea como objeto
temporal y se une con `compose` usando una precondición de generación, con reintento si dos
llamadas chocan.

## 5. Fases (cada fase es uno o varios commits)

1. **Base**: copiar la app anterior, `.gitignore`, README y este plan. Crear las ramas `dev` y `prod`.
2. **Almacenamiento**: `app/storage.py` (descargar y subir desde `gs://` o una ruta local) y `MODEL_URI` en lugar de Hugging Face.
3. **Registro de predicciones**: `app/predicciones.py` y llamarlo en `/segment`, `/analyze/crops` y `/analyze/satellite`. Variable `APP_ENV`.
4. **Scripts**: `descargar_modelo.py`, `descargar_datos_prueba.py`, `generar_linea_base.py` y `subir_modelo.py` (este último solo lo corres tú una vez para subir el modelo al bucket).
5. **Pruebas**:
   - `test_modelo_responde.py`: con una imagen y un prompt fijos, las salidas tienen la forma correcta, los puntajes están en [0, 1] y hay al menos una máscara.
   - `test_metricas.py`: análisis satelital de cada imagen de prueba comparado con su línea base (sección 5.1).
   - `test_api.py` (rápido, con un modelo falso): endpoints y escritura en el archivo de predicciones.
6. **Docker**: el Dockerfile toma el modelo de `./models` (descargado en el pipeline). Se agrega `.dockerignore`.
7. **Pipeline**: `cicd.yml` con `lint` → `test` → `build-promote`, usando los environments `dev` y `prod`.
8. **Documentación**: README con la configuración de la nube, los secretos y cómo probar los endpoints.

### 5.1 Datos de prueba y métrica

Son seis imágenes satelitales de las pruebas manuales del 2026-12-02 (modelo q4 en GPU, mosaico 2×2).
Están preparadas en `test_data/`, que git ignora. Se suben al bucket en `test-data/`.

| Imagen | Umbral | Parcelas | Cobertura | Vigorosa | Moderada | Suelo | Nota |
|---|---|---|---|---|---|---|---|
| `sat_01_mosaico_agricola` | 0.10 | 475 | 71.8% | 62.0% | 5.6% | 32.4% | |
| `sat_02_pueblo_oblicua` | 0.10 | 135 | 70.7% | 75.2% | 8.6% | 16.2% | Caso difícil: vista oblicua, el pueblo sale como parcela |
| `sat_03_campos_secos` | 0.10 | 359 | 81.8% | 9.8% | 5.0% | 85.2% | Temporada seca |
| `sat_04_meandros_rio` | 0.02 | 389 | 59.0% | 43.8% | 15.7% | 40.4% | |
| `sat_05_parcelas_bosque` | 0.02 | 260 | 68.2% | 72.2% | 14.4% | 13.4% | |
| `sat_06_embalse` | 0.02 | 154 | 79.0% | 91.9% | 5.2% | 2.9% | El bosque de ribera sale como vigorosa |

`manifest.json` guarda, para cada imagen, los parámetros exactos de `/analyze/satellite` y su línea base.

**Métrica:** cobertura de parcelas (% de la imagen delimitada) y distribución vigorosa / moderada / suelo.
El test falla si un modelo nuevo se aleja de la línea base más de la tolerancia de `tests/umbrales.json`:

- cobertura: ±5 puntos;
- % vigorosa, moderada y suelo: ±7 puntos;
- número de parcelas: ±20% (el número de parcelas varía más; la cobertura es la métrica principal);
- cobertura media de los casos normales (sin `sat_02`) ≥ 60%, como piso absoluto.

`sat_02` se reporta pero no hace fallar el pipeline (`caso_dificil: true`).

La línea base viene de la GPU y el runner usa CPU, así que los números pueden variar un poco.
La primera corrida del pipeline sirve para confirmarla: si la diferencia es solo numérica, se
regenera la línea base en CPU con `scripts/generar_linea_base.py`.

Con 6 imágenes y mosaico 2×2 son 24 pasadas del encoder de visión. En el runner de GitHub (4 vCPU)
puede tardar unos 40–60 min. Para acortarlo, el test usa `tiles=1` y una línea base propia de CPU
(se decide en la primera corrida).

## 6. Lo que te toca a ti (despliegue)

1. Proyecto de GCP con facturación, y las APIs de Cloud Run, Artifact Registry y Cloud Storage habilitadas.
2. Bucket, por ejemplo `sam3-cultivos-mlops`, con el modelo subido (`scripts/subir_modelo.py`) y los datos de prueba.
3. Repositorio de Artifact Registry (Docker).
4. Una cuenta de servicio para GitHub con los roles Run Admin, Artifact Registry Writer, Storage Object Admin y Service Account User. Va mejor con Workload Identity Federation; también sirve una llave JSON en un secreto.
5. Una cuenta de servicio para Cloud Run con Storage Object User sobre el bucket (para leer el modelo y escribir las predicciones).
6. En GitHub, en *Settings → Environments* (`dev` y `prod`), poner los secretos y variables:

| Nombre | Tipo | Ejemplo |
|---|---|---|
| `GCP_PROJECT_ID` | variable | `mi-proyecto` |
| `GCP_REGION` | variable | `us-central1` |
| `GCP_SA_KEY` o `GCP_WIF_PROVIDER` + `GCP_SA_EMAIL` | secreto | — |
| `AR_REPO` | variable | `sam3` |
| `MODEL_URI` | variable | `gs://sam3-cultivos-mlops/models/sam3/v1` |
| `TEST_DATA_URI` | variable | `gs://sam3-cultivos-mlops/test-data` |
| `PREDICCIONES_URI` | variable | `gs://sam3-cultivos-mlops/predicciones` |
| `RUN_SA_EMAIL` | variable | cuenta de servicio de Cloud Run |

## 7. Riesgos y decisiones

- **SAM 3 en CPU es lento**: unos 2–3 min por imagen en el runner de GitHub. La etapa de test usa 3–5 imágenes, unos 15 min. En Cloud Run, sin GPU, conviene un timeout de 900 s.
- **Sin máscaras etiquetadas**: la métrica es de regresión contra la línea base (sección 5.1), no de exactitud absoluta. Detecta si un modelo nuevo cambia el comportamiento, que es lo que pide la rúbrica.
- **Vigor no es aptitud**: la app mide el vigor actual por color. "Suelo/cosechada" no significa "no apta" (ver `sat_03`), y zonas urbanas, agua o bosque pueden contarse como parcelas (`sat_02`, `sat_06`).
- **Mejora futura**: una clase "no cultivable" que enmascare antes `building`, `water`, `forest` y `road` con SAM 3. Así el resultado queda en apta con cultivo / apta en barbecho / no cultivable.
