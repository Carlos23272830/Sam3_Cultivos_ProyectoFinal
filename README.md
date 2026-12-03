# SAM 3 · Cultivos — despliegue automático (proyecto final)

Sistema de despliegue automático para un modelo de segmentación de imágenes satelitales de cultivos.
Usa **SAM 3 en formato ONNX** para delimitar cada parcela de una imagen satelital y clasificar
su vigor por color: vegetación vigorosa, vegetación moderada o suelo/cosechada.

Cada push a `dev` o `prod` ejecuta un pipeline de GitHub Actions. El pipeline prueba el modelo y,
si pasa, construye el contenedor y actualiza el endpoint de esa rama en Cloud Run.

## Integrantes

- Carlos Villada
- Nicolai Potes

---

## Arquitectura

```
push a dev / prod
   └─ GitHub Actions (.github/workflows/cicd.yml)
        ├─ lint           ruff
        ├─ test           pruebas rápidas (modelo falso)
        │                 descarga datos de prueba (bucket) + modelo (Hugging Face)
        │                 prueba 1: el modelo responde · prueba 2: sin cambio significativo en la métrica
        └─ build/promote  docker build (el modelo se descarga en el build) → Artifact Registry
                          → Cloud Run: sam3-cultivos-dev | sam3-cultivos-prod → verificación /health

Cloud Run (un servicio por rama)
   cada análisis → una línea en gs://<bucket>/predicciones/predicciones_<rama>.txt
```

| Rama | Servicio (endpoint) | Archivo de predicciones |
|---|---|---|
| `dev` | `sam3-cultivos-dev` | `predicciones_dev.txt` |
| `prod` | `sam3-cultivos-prod` | `predicciones_prod.txt` |

Flujo de trabajo: los cambios se suben a `dev`. Cuando el endpoint de dev funciona, se pasan a
`prod` con un merge o un pull request de `dev` a `prod`, y el pipeline despliega producción.

## Cómo se cumple cada requisito

| Requisito | Dónde |
|---|---|
| Repo en GitHub con CI/CD en GitHub Actions | [.github/workflows/cicd.yml](.github/workflows/cicd.yml) |
| Ramas `dev` y `prod`, cada una con su endpoint | job `build-promote`: servicio `sam3-cultivos-<rama>` y GitHub Environment `<rama>` |
| Etapa **test** | job `test` |
| Etapa **build/promote** | job `build-promote` |
| El `.onnx` no está en el repo, solo una referencia | `.gitignore` bloquea `*.onnx`. La referencia es `SAM3_REPO_ID` + `SAM3_REVISION` ([app/sam3.py](app/sam3.py)) |
| Test: datos de prueba desde un bucket | [scripts/descargar_datos_prueba.py](scripts/descargar_datos_prueba.py) (`TEST_DATA_URI`) |
| Test: se obtiene el modelo | [scripts/descargar_modelo.py](scripts/descargar_modelo.py) |
| Prueba 1: el modelo responde con entradas definidas | [tests/test_modelo_responde.py](tests/test_modelo_responde.py) |
| Prueba 2: no hay cambio significativo en una métrica | [tests/test_metricas.py](tests/test_metricas.py) + [tests/umbrales.json](tests/umbrales.json) |
| Dockerfile con app FastAPI; el build obtiene el modelo | [Dockerfile](Dockerfile) |
| El contenedor se envía a la solución de despliegue y se actualiza el endpoint | `docker push` a Artifact Registry + `gcloud run deploy` |
| El pipeline corre en cada push a `dev` o `prod` | `on: push: branches: [dev, prod]` |
| Cada llamada agrega una línea a `predicciones_dev.txt` / `predicciones_prod.txt` en un bucket | [app/predicciones.py](app/predicciones.py) |

---

## La aplicación

La interfaz web (`/`) tiene tres pestañas:

- **🛰️ Satelital**: sube una imagen satelital. SAM 3 delimita las parcelas (prompts `plot of land`,
  `field`, `crop field`, con mosaico opcional 2×2 o 3×3) y cada parcela se clasifica por su
  porcentaje de píxeles verdes. Cada análisis es una predicción y queda registrado.
- **🕘 Historial**: análisis guardados a mano, con la imagen y el resultado.
- **📋 Reporte**: total de predicciones, promedios y las últimas predicciones del archivo del entorno.

### API

| Método | Ruta | Uso |
|---|---|---|
| GET | `/health` | estado, modelo (`repo@revisión:variante`), dispositivo, entorno y archivo de predicciones |
| POST | `/images?encode=false` | subir imagen (multipart `file`) → `image_id` |
| POST | `/analyze/satellite` | `{image_id, prompts?, tiles?, threshold?, min_area_pct?, hue_green?, vigor_min?, bare_max?, meters_per_pixel?}` → parcelas, resumen y capas. **Registra la predicción.** |
| GET | `/predicciones?ultimas=20` | resumen del archivo de predicciones y las últimas líneas |
| GET | `/predicciones.txt` | archivo de predicciones completo |
| GET/POST/DELETE | `/history...` | historial |

Ejemplo:

```bash
URL=https://sam3-cultivos-dev-xxxxx.europe-west1.run.app
ID=$(curl -s -F file=@campo.png "$URL/images?encode=false" | jq -r .image_id)
curl -s -X POST "$URL/analyze/satellite" -H 'Content-Type: application/json' \
     -d "{\"image_id\": \"$ID\", \"tiles\": 2, \"threshold\": 0.1}" | jq .summary
curl -s "$URL/predicciones.txt" | tail -1
```

### Formato del archivo de predicciones

Una línea JSON por llamada a `/analyze/satellite`. Se lee con `pandas.read_json(ruta, lines=True)`:

```json
{"fecha": "2026-12-03T15:04:05+00:00", "entorno": "prod", "endpoint": "/analyze/satellite",
 "modelo": "tepirale/sam3-ONNX@main:q4", "imagen": {"id": "…", "nombre": "campo.png", "ancho": 809, "alto": 458},
 "params": {"tiles": 2, "threshold": 0.1, "…": "…"},
 "prediccion": {"parcelas": 475, "cobertura_pct": 71.8, "vigorosa_pct": 62.0, "moderada_pct": 5.6,
                "suelo_pct": 32.4, "vari_medio": 0.133, "area_total_ha": null},
 "segundos": 7.8, "parcelas_en_cache": false}
```

(En el archivo real cada registro ocupa una sola línea.)

Los objetos de Cloud Storage no se pueden editar. Para agregar una línea se sube como objeto
temporal y se une al archivo con `compose`, usando una precondición de generación para que dos
peticiones simultáneas no se pisen. Si el bucket falla, la predicción se responde igual
(`"prediccion_registrada": false`) y el error queda en los logs.

---

## Modelo

El `.onnx` **no está en el repositorio**. Se descarga de Hugging Face según estas variables:

| Variable | Por defecto | Uso |
|---|---|---|
| `SAM3_REPO_ID` | `tepirale/sam3-ONNX` | repositorio del modelo |
| `SAM3_REVISION` | `main` | rama, tag o commit |
| `SAM3_VARIANT` | `q4` | `q4`, `uint8`, `int8`, `fp32` (`q4f16` y `fp16` fallan en onnxruntime) |

**Desplegar un modelo nuevo** = cambiar estas variables en *Settings → Secrets and variables →
Actions → Variables* y hacer push. El pipeline prueba el modelo nuevo contra la línea base antes
de desplegarlo. Si cambia de forma significativa, la etapa test falla y el endpoint no se toca.

## Datos de prueba y métrica

Las imágenes de prueba **no están en el repositorio**. Viven en el bucket (`TEST_DATA_URI`):

```
gs://<bucket>/test-data/
    manifest.json        parámetros + línea base de cada imagen
    imagenes/sat_01_mosaico_agricola.png … sat_06_embalse.png
```

`TEST_DATA_URI` también acepta un dataset de Hugging Face (`hf://datasets/usuario/repo`) o una carpeta local.

La **prueba 2** analiza cada imagen y compara contra su línea base:

| Métrica | Tolerancia |
|---|---|
| cobertura de parcelas (% de la imagen) | ±5 puntos |
| % vigorosa / moderada / suelo | ±7 puntos |
| VARI medio | ±0.05 |
| número de parcelas | ±20% |
| cobertura media de los casos normales | ≥ 60% |

`sat_02_pueblo_oblicua` está marcado como caso difícil: se reporta pero no bloquea el pipeline.
La tabla con los resultados aparece en el resumen de cada ejecución de Actions y como artefacto
(`reporte-metricas-<rama>`).

**Regenerar la línea base** (cuando se acepta un modelo nuevo como referencia, o para cambiar el mosaico):

```bash
python scripts/generar_linea_base.py --datos test_data --url https://sam3-cultivos-dev-xxxxx.run.app  # rápido con GPU
python scripts/generar_linea_base.py --datos test_data --modelo models                              # modelo local (CPU)
gcloud storage cp test_data/manifest.json gs://<bucket>/test-data/manifest.json
```

> **Tiempo de la etapa test:** el runner de GitHub no tiene GPU. SAM 3 en CPU tarda unos 2–3 min
> por pasada del encoder y el mosaico 2×2 hace 4 pasadas por imagen, así que los 6 casos pueden
> tardar 40–60 min. Para acortarlo, regenera la línea base con `--tiles 1`: quedan 6 pasadas, unos 15 min.

---

## Despliegue (Google Cloud)

> ⚠️ **No uses "Implementar continuamente desde un repositorio" (Cloud Build) en Cloud Run** para
> este proyecto. Ese activador despliega en cada push **sin correr las pruebas**. El despliegue lo
> hace el job `build-promote` de GitHub Actions, que solo corre si `test` pasó. El primer
> `gcloud run deploy` del pipeline crea los servicios.

### 1. Recursos (una sola vez)

```bash
PROJECT=mi-proyecto
REGION=europe-west1
BUCKET=sam3-cultivos-mlops

gcloud config set project $PROJECT
gcloud services enable run.googleapis.com artifactregistry.googleapis.com storage.googleapis.com iam.googleapis.com

# Bucket: datos de prueba + archivos de predicciones
gcloud storage buckets create gs://$BUCKET --location=$REGION
gcloud storage cp -r test_data/* gs://$BUCKET/test-data/

# Repositorio de imágenes
gcloud artifacts repositories create sam3 --repository-format=docker --location=$REGION

# Cuenta de servicio de GitHub Actions (construye, sube y despliega; lee los datos de prueba)
gcloud iam service-accounts create github-cicd
GH_SA=github-cicd@$PROJECT.iam.gserviceaccount.com
for r in roles/run.admin roles/artifactregistry.writer roles/iam.serviceAccountUser; do
  gcloud projects add-iam-policy-binding $PROJECT --member=serviceAccount:$GH_SA --role=$r
done
gcloud storage buckets add-iam-policy-binding gs://$BUCKET --member=serviceAccount:$GH_SA --role=roles/storage.objectViewer
gcloud iam service-accounts keys create gcp-key.json --iam-account=$GH_SA

# Cuenta de servicio de los servicios de Cloud Run (escriben las predicciones)
gcloud iam service-accounts create sam3-run
gcloud storage buckets add-iam-policy-binding gs://$BUCKET \
  --member=serviceAccount:sam3-run@$PROJECT.iam.gserviceaccount.com --role=roles/storage.objectUser
```

### 2. Secretos y variables de GitHub

```bash
gh secret set GCP_SA_KEY < gcp-key.json && rm gcp-key.json
gh variable set GCP_PROJECT_ID   --body "$PROJECT"
gh variable set GCP_REGION       --body "$REGION"
gh variable set AR_REPO          --body sam3
gh variable set TEST_DATA_URI    --body "gs://$BUCKET/test-data"
gh variable set PREDICCIONES_URI --body "gs://$BUCKET/predicciones"
gh variable set RUN_SA_EMAIL     --body "sam3-run@$PROJECT.iam.gserviceaccount.com"
```

| Nombre | Tipo | Obligatorio | Uso |
|---|---|---|---|
| `GCP_SA_KEY` | secreto | sí* | llave JSON de `github-cicd` |
| `GCP_WIF_PROVIDER` + `GCP_SA_EMAIL` | variables | sí* | alternativa sin llave (Workload Identity Federation) |
| `GCP_PROJECT_ID`, `GCP_REGION` | variables | sí | proyecto y región |
| `TEST_DATA_URI` | variable | sí | origen de los datos de prueba |
| `PREDICCIONES_URI` | variable | sí | carpeta de los archivos de predicciones |
| `AR_REPO` | variable | no (`sam3`) | repositorio de Artifact Registry |
| `RUN_SA_EMAIL` | variable | recomendado | cuenta de servicio de Cloud Run |
| `RUN_GPU` | variable | no | `true` = NVIDIA L4 (requiere cuota) e imagen con CUDA |
| `RUN_CPU`, `RUN_MEMORY` | variables | no (`4`, `16Gi`) | recursos del servicio |
| `SAM3_REPO_ID`, `SAM3_REVISION`, `SAM3_VARIANT` | variables | no | qué modelo desplegar |
| `HF_TOKEN` | secreto | no | solo si el repo del modelo es privado |

\* Uno de los dos métodos de autenticación.

Las variables pueden ser del repositorio (valen para las dos ramas) o de cada Environment
(`dev` y `prod`), si una rama necesita otro valor. En el Environment `prod` se pueden exigir
revisores antes de desplegar (*Settings → Environments → prod → Required reviewers*).

### 3. Recursos de Cloud Run

SAM 3 necesita mucha más memoria que un modelo tabular: el encoder de imagen crea buffers de
varios GB. Con 1 CPU y 1 GiB el contenedor no arranca. Por defecto el pipeline usa **4 CPU,
16 GiB, timeout 900 s y mínimo 0 instancias** (se apaga sin tráfico y no cobra). En CPU un
análisis con mosaico 2×2 tarda varios minutos; con `RUN_GPU=true` (L4) baja a unos 8 s.

---

## Desarrollo local

```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt

ruff check .
pytest -m "not modelo"                                 # pruebas rápidas, sin modelo

python scripts/descargar_modelo.py --dir models        # desde Hugging Face
python scripts/descargar_datos_prueba.py --origen gs://<bucket>/test-data --dir test_data
pytest -m modelo                                       # pruebas 1 y 2 con el modelo real
```

Con Docker (CPU): `docker compose up -d --build` y abrir http://localhost:8000. Las predicciones
quedan en el volumen, en `/data/predicciones/predicciones_local.txt`.

## Limitaciones

- La app mide el **vigor actual** por color (RGB), no la aptitud del suelo: "suelo/cosechada" puede
  ser tierra en barbecho apta para cultivar. Casco urbano, agua o bosque pueden quedar como parcelas.
  Mejora propuesta: enmascarar antes `building`, `water`, `forest` y `road` con SAM 3 (ver [docs/PLAN.md](docs/PLAN.md)).
- Imágenes oblicuas o con marca de agua dan malos resultados: usar imágenes cenitales.
- Los pesos de SAM 3 tienen la **SAM License** de Meta (no Apache): revisarla antes de un uso comercial.
- La app no tiene usuarios: con `--allow-unauthenticated`, cualquiera con la URL puede usarla y borrar el historial.
