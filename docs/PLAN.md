# Plan del proyecto final: despliegue automático de SAM 3 · Cultivos

## 1. Objetivo

Partimos de la app existente (FastAPI + SAM 3 en ONNX para salud de cultivos y segmentación).
Hay que construir un sistema que, con cada cambio en `dev` o `prod`, pruebe un modelo nuevo y lo
despliegue solo en el endpoint de esa rama.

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
| Prueba 2: la métrica no cae por debajo de un umbral | `tests/test_metricas.py`: mIoU de vegetación ≥ umbral de `tests/umbrales.json` |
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
   test-data/imagenes/*.jpg + test-data/mascaras/*.png + test-data/manifest.json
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
4. **Scripts**: `descargar_modelo.py`, `descargar_datos_prueba.py` y `subir_modelo.py` (este último solo lo corres tú una vez para subir el modelo al bucket).
5. **Pruebas**:
   - `test_modelo_responde.py`: con una imagen y un prompt fijos, las salidas tienen la forma correcta, los puntajes están en [0, 1] y hay al menos una máscara.
   - `test_metricas.py`: mIoU de la máscara de vegetación contra las máscaras de referencia ≥ umbral.
   - `test_api.py` (rápido, con un modelo falso): endpoints y escritura en el archivo de predicciones.
6. **Docker**: el Dockerfile toma el modelo de `./models` (descargado en el pipeline). Se agrega `.dockerignore`.
7. **Pipeline**: `cicd.yml` con `lint` → `test` → `build-promote`, usando los environments `dev` y `prod`.
8. **Documentación**: README con la configuración de la nube, los secretos y cómo probar los endpoints.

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
- **Datos de referencia**: hacen falta máscaras de vegetación etiquetadas para medir el mIoU. Si no las hay, el plan B es usar como métrica la exactitud del veredicto (sana/estresada/árida) sobre imágenes etiquetadas a mano.
- **Umbral de la métrica**: se fija corriendo el modelo actual una vez (línea base) y dejando un margen, por ejemplo línea base − 0.05.
