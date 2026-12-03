# SAM 3 · Cultivos — Proyecto final (despliegue automático)

Sistema de despliegue automático para el modelo **SAM 3 (ONNX)** de análisis de cultivos.
Cada push a las ramas `dev` o `prod` ejecuta un pipeline de GitHub Actions que prueba el modelo
y, si pasa, construye el contenedor y lo despliega en su endpoint.

| Rama | Endpoint | Archivo de predicciones |
|---|---|---|
| `dev` | servicio `sam3-cultivos-dev` | `predicciones_dev.txt` |
| `prod` | servicio `sam3-cultivos-prod` | `predicciones_prod.txt` |

- El modelo `.onnx` **no está en el repositorio**: se descarga del bucket en las etapas de test y build.
- Los datos de prueba tampoco: la etapa de test los obtiene del bucket.

El plan de trabajo está en [docs/PLAN.md](docs/PLAN.md).

## Integrantes

- Carlos Villada
- Nicolai Potes
