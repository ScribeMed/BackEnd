# BackEnd - ScribeMed

API del asistente clínico inteligente basado en NLP (FastAPI + microservicios de IA).

## Requisitos

- Python 3.11+
- PostgreSQL 16 (o Docker)
- Ollama con `qwen2.5:14b-instruct-q4_K_M` (Sprint 4)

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

## Estructura

```
BackEnd/
├── api/          # Endpoints (auth, pacientes, consultas, historias)
├── ai/           # Microservicios IA (whisper, ner, llm) - Sprint 2-4
├── models/       # SQLAlchemy (User, Patient, Consulta, Historia)
├── core/         # config, security (JWT), database
├── tests/        # unit/, integration/, e2e/
├── scripts/      # Utilidades
├── docker/       # Dockerfile + docker-compose.yml (PostgreSQL)
├── requirements.txt
└── .env.example
```

## Endpoints principales (Sprint 1)

| Método | Ruta | Descripción |
|--------|------|-------------|
| POST | `/api/v1/auth/register` | Registro con rol |
| POST | `/api/v1/auth/login` | Login (JWT) |
| POST | `/api/v1/pacientes` | Crear paciente |
| GET | `/api/v1/pacientes` | Listar pacientes |
| POST | `/api/v1/consultas` | Crear consulta |
| POST | `/api/v1/historias` | Crear historia clínica |
| GET | `/api/v1/health` | Health check |

## Estrategia Git

GitHub Flow: `main` → `develop` → `feature/*` (PR obligatorio, Conventional Commits).
