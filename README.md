# BackEnd - ScribeMed

API del asistente clínico inteligente basado en NLP (FastAPI + módulos de IA).

## Requisitos

- Python 3.10 (según ADR-0006 D3)
- PostgreSQL 16 (o Docker)
- Ollama con `qwen2.5:14b-instruct-q4_K_M` (para generación de historias)

## Setup rápido

```powershell
# 1. Levantar PostgreSQL
docker compose -f docker/docker-compose.yml up -d

# 2. Entorno virtual
python -m venv .venv
.venv\Scripts\Activate.ps1

# 3. Dependencias
pip install -r requirements.txt

# 4. Variables de entorno
Copy-Item .env.example .env

# 5. Ejecutar
uvicorn api.main:app --reload
```

La API queda en `http://localhost:8000/api/v1/docs` (Swagger).

## Verificación

```powershell
python -m pytest tests/unit -q     # suite unitaria (107 pruebas)
```

## Estructura

```
BackEnd/
├── api/
│   ├── main.py            # App FastAPI, CORS, lifespan (LLM + mantenimiento)
│   ├── dependencies.py    # Usuario actual y control de rol
│   └── routers/           # auth, pacientes, consultas, historias, admin
├── ai/                    # Modulos IA: whisper, ner, llm, rag, fhir, pdf,
│                          # pipeline, backup
├── models/                # SQLAlchemy: User, Patient, Consulta, Historia,
│                          # AuditLog, AccessLog, SystemConfig, SystemLog
├── core/                  # config, security (JWT), database,
│                          # purge (HU25), backup (HU30)
├── tests/unit/            # pytest (107 pruebas)
├── scripts/               # seed_admin y utilidades
├── docker/                # Dockerfile + docker-compose.yml (PostgreSQL)
├── requirements.txt
└── .env.example
```

## Endpoints principales

Método | Ruta | Descripción
-------|------|------------
POST | `/api/v1/auth/register` | Alta de usuarios — **solo administrador** (token admin; anónimo/médico → 403 *"No cuenta con permisos para realizar esta acción"*)
POST | `/api/v1/auth/login` | Login (JWT)
GET | `/api/v1/auth/access-log` | Auditoría de accesos (HU24)
POST | `/api/v1/pacientes` | Crear paciente
GET | `/api/v1/pacientes` | Listar pacientes
GET | `/api/v1/pacientes/{id}` | Ficha del paciente
GET | `/api/v1/pacientes/{id}/consultas` | Consultas del paciente (HU14)
GET | `/api/v1/consultas` | Listar consultas del médico actual
POST | `/api/v1/consultas` | Crear consulta (consentimiento HU17)
PATCH | `/api/v1/consultas/{id}` | Registrar consentimiento informado (HU17)
PATCH | `/api/v1/consultas/{id}/transcripcion` | Corregir transcripción (R01)
POST | `/api/v1/consultas/{id}/audio` | Subir audio → Whisper + NER
GET | `/api/v1/consultas/{id}` | Consulta con transcripción
GET | `/api/v1/consultas/{id}/entidades` | Entidades detectadas (NER)
POST | `/api/v1/consultas/{id}/historia` | Generar historia (RAG + Qwen2.5)
GET | `/api/v1/consultas/{id}/historia` | Historia clínica
GET | `/api/v1/consultas/{id}/pdf` | Exportar PDF
POST | `/api/v1/consultas/{id}/backup` | Respaldo puntual (HU30)
POST | `/api/v1/historias` | Alta de historia en borrador (seed de la suite)
GET | `/api/v1/historias/{id}` | Historia por id
PUT | `/api/v1/historias/{id}/contenido` | Editar campo (HU11)
PUT | `/api/v1/historias/{id}/fhir` | Guardar recurso FHIR (HU28)
POST | `/api/v1/historias/{id}/confirmar` | Confirmar historia (HU20/21)
GET | `/api/v1/historias/{id}/audit` | Auditoría de ediciones (HU13)
GET | `/api/v1/admin/metricas` | Métricas de IA y calidad (HU29 + Tabla 10, filtro `desde`/`hasta`)
GET | `/api/v1/admin/config` | Política de purga y respaldo (HU25/HU30)
PUT | `/api/v1/admin/config` | Guardar política (HU25/HU30)
GET | `/api/v1/admin/usuarios` | Gestión de usuarios (HU23)
GET | `/api/v1/health` | Health check del servicio

## Mantenimiento automático

- **HU25**: hilo daemon que purga los archivos temporales de audio que superan
  la política configurada (`purga_max_age_hours`) y lo registra en `system_log`.
- **HU30**: respaldo lógico de la base de datos a `./backups/` según
  `backup_frecuencia_dias`; éxitos y fallos quedan en `system_log`.

## Estrategia Git

GitHub Flow: `main` → `develop` → `feature/*` (PR obligatorio, Conventional Commits).
