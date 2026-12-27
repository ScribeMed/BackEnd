"""Tests HU25 (purga de temporales), HU30 (respaldo programado) y HU23
(gestion de usuarios: listado solo admin).

Usan TestClient contra la app real (sin lifespan, como el resto de la
suite). La logica de purga/backup se prueba llamando a las funciones de
core/ directamente sobre la sesion real.
"""

import os
import tempfile
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from api.main import app
from core import backup as backup_core
from core import purge as purge_core
from core.database import SessionLocal

client = TestClient(app)

PWD = "clave12345"


def _admin_headers() -> dict[str, str]:
    from core.config import settings

    r = client.post(
        "/api/v1/auth/login",
        data={
            "username": settings.seed_admin_username,
            "password": settings.seed_admin_password,
        },
    )
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _logultimo(tipo: str) -> dict | None:
    from models.system import SystemLog
    from sqlalchemy import select

    db = SessionLocal()
    try:
        fila = db.scalars(
            select(SystemLog)
            .where(SystemLog.tipo == tipo)
            .order_by(SystemLog.id.desc())
            .limit(1)
        ).first()
        if fila is None:
            return None
        return {"detalle": fila.detalle, "exito": fila.exito}
    finally:
        db.close()


# ── HU25: politica de purga de archivos temporales ──────────────────


def test_hu25_politica_se_guarda_y_registra():
    admin = _admin_headers()
    r = client.put(
        "/api/v1/admin/config",
        headers=admin,
        json={"purga_max_age_hours": 48},
    )
    assert r.status_code == 200, r.text
    assert r.json()["purga_max_age_hours"] == 48

    # queda persistida y registrada en el log interno
    r_get = client.get("/api/v1/admin/config", headers=admin)
    assert r_get.status_code == 200
    assert r_get.json()["purga_max_age_hours"] == 48

    registro = _logultimo("config")
    assert registro is not None
    assert "purga" in registro["detalle"].lower()


def test_hu25_politica_rechaza_valores_invalidos():
    admin = _admin_headers()
    r = client.put(
        "/api/v1/admin/config", headers=admin, json={"purga_max_age_hours": 0}
    )
    assert r.status_code == 422
    r2 = client.put("/api/v1/admin/config", headers=admin, json={})
    assert r2.status_code == 400  # sin cambios que guardar


def test_hu25_purga_elimina_lo_que_supera_la_politica():
    """Esc. 2: archivo viejo se elimina + se registra; el fresco permanece."""
    viejo = Path(tempfile.gettempdir()) / f"consulta_purgtest_{uuid.uuid4().hex}.wav"
    fresco = Path(tempfile.gettempdir()) / f"consulta_purgtest_{uuid.uuid4().hex}.wav"
    viejo.write_bytes(b"x")
    fresco.write_bytes(b"y")
    hace_30h = time.time() - 30 * 3600
    os.utime(viejo, (hace_30h, hace_30h))
    try:
        db = SessionLocal()
        try:
            eliminados = purge_core.purgar_archivos_temporales(db, 24)
        finally:
            db.close()

        assert eliminados >= 1
        assert not viejo.exists()  # superaba la politica
        assert fresco.exists()  # dentro de la politica: no se toca

        registro = _logultimo("purga")
        assert registro is not None
        assert registro["exito"] is True
        assert "archivo" in registro["detalle"].lower()
    finally:
        viejo.unlink(missing_ok=True)
        fresco.unlink(missing_ok=True)


def test_hu25_solo_toca_los_temporales_de_consultas():
    """Nunca purga archivos que no sean consulta_* (seguridad)."""
    ajeno = Path(tempfile.gettempdir()) / f"no_consulta_{uuid.uuid4().hex}.tmp"
    ajeno.write_bytes(b"z")
    hace_30h = time.time() - 30 * 3600
    os.utime(ajeno, (hace_30h, hace_30h))
    try:
        db = SessionLocal()
        try:
            purge_core.purgar_archivos_temporales(db, 1)
        finally:
            db.close()
        assert ajeno.exists()
    finally:
        ajeno.unlink(missing_ok=True)


def test_hu05_huerfano_se_purga_en_el_cron():
    """HU05: si el borrado del audio falla, el cron lo elimina.

    El endpoint marca el temporal con ``.huerfano`` y el tick de
    mantenimiento (cada 300 s) lo borra muy dentro de la hora que
    exige la tesis.
    """
    huerfano = Path(tempfile.gettempdir()) / (
        f"consulta_purgtest_{uuid.uuid4().hex}.wav{purge_core.SUFIJO_HUERFANO}"
    )
    huerfano.write_bytes(b"h")
    try:
        db = SessionLocal()
        try:
            eliminados = purge_core.purgar_huerfanos(db)
        finally:
            db.close()

        assert eliminados >= 1
        assert not huerfano.exists()

        registro = _logultimo("purga")
        assert registro is not None
        assert "huerfano" in registro["detalle"].lower()
    finally:
        huerfano.unlink(missing_ok=True)


# ── HU30: copia de seguridad programada ─────────────────────────────


def test_hu30_ejecutar_backup_registra_exito():
    db = SessionLocal()
    try:
        ok, detalle = backup_core.ejecutar_backup(db)
    finally:
        db.close()
    assert ok is True
    assert "tablas" in detalle

    from models.system import SystemLog
    from sqlalchemy import select

    db = SessionLocal()
    try:
        fila = db.scalars(
            select(SystemLog)
            .where(SystemLog.tipo == "backup", SystemLog.exito.is_(True))
            .order_by(SystemLog.id.desc())
            .limit(1)
        ).first()
        assert fila is not None
        ruta = Path(fila.archivo)
    finally:
        db.close()

    assert ruta.exists()
    assert ruta.name.startswith("scribemed_backup_")
    import json

    datos = json.loads(ruta.read_text(encoding="utf-8"))
    assert "users" in datos and "consultas" in datos
    ruta.unlink(missing_ok=True)


def test_hu30_fallo_registra_error_para_la_alerta(monkeypatch):
    """Esc. 2: si el respaldo falla queda en el log (exito=False)."""
    # Directorio imposible: apunta a un archivo, no a una carpeta
    bloqueo = Path(tempfile.gettempdir()) / f"backup_bloqueo_{uuid.uuid4().hex}"
    bloqueo.write_bytes(b"")
    monkeypatch.setattr(backup_core, "DIRECTORIO_BACKUPS", bloqueo)
    try:
        db = SessionLocal()
        try:
            ok, detalle = backup_core.ejecutar_backup(db)
        finally:
            db.close()
        assert ok is False
        assert "Error al generar la copia de seguridad" in detalle

        registro = _logultimo("backup")
        assert registro is not None
        assert registro["exito"] is False

        # el panel recibe la ultima ejecucion para mostrar la alerta
        db2 = SessionLocal()
        try:
            ultimo = backup_core.ultimo_backup(db2)
        finally:
            db2.close()
        assert ultimo is not None
        assert ultimo["exito"] is False
    finally:
        bloqueo.unlink(missing_ok=True)


def test_hu30_verificar_programado_reprograma():
    """Si la fecha programada toco, ejecuta el respaldo y reprograma."""
    db = SessionLocal()
    ruta_creada: str | None = None
    try:
        # en el pasado -> toca ejecutar
        pasada = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        backup_core._guardar_config(db, backup_core.CLAVE_PROXIMA, pasada)
        assert backup_core.verificar_backup_programado(db) is True

        # tras ejecutar, la proxima queda en el futuro
        proxima_raw = backup_core._valor_config(db, backup_core.CLAVE_PROXIMA, "")
        proxima = datetime.fromisoformat(proxima_raw)
        if proxima.tzinfo is None:
            proxima = proxima.replace(tzinfo=timezone.utc)
        assert proxima > datetime.now(timezone.utc)
        assert backup_core.verificar_backup_programado(db) is False

        # sin fecha configurada: solo programa, no ejecuta
        backup_core._guardar_config(db, backup_core.CLAVE_PROXIMA, "")
        assert backup_core.verificar_backup_programado(db) is False

        from models.system import SystemLog
        from sqlalchemy import select

        fila = db.scalars(
            select(SystemLog)
            .where(SystemLog.tipo == "backup", SystemLog.exito.is_(True))
            .order_by(SystemLog.id.desc())
            .limit(1)
        ).first()
        ruta_creada = fila.archivo if fila else None
    finally:
        db.close()
    if ruta_creada:
        Path(ruta_creada).unlink(missing_ok=True)


def test_hu30_config_frecuencia():
    admin = _admin_headers()
    r = client.put(
        "/api/v1/admin/config",
        headers=admin,
        json={"backup_frecuencia_dias": 7},
    )
    assert r.status_code == 200, r.text
    assert r.json()["backup_frecuencia_dias"] == 7

    r_get = client.get("/api/v1/admin/config", headers=admin)
    assert r_get.json()["backup_frecuencia_dias"] == 7
    assert "backup_ultimo" in r_get.json()


# ── HU23: gestion de usuarios (listado solo admin) ──────────────────


def test_hu23_listado_usuarios_solo_admin():
    _, medico = _register_headers()
    r = client.get("/api/v1/admin/usuarios", headers=medico)
    assert r.status_code == 403
    assert "No cuenta con permisos" in r.json()["detail"]

    r_sin = client.get("/api/v1/admin/usuarios")
    assert r_sin.status_code in (401, 403)


def test_hu23_listado_usuarios_incluye_registrados():
    username, _ = _register_headers()
    admin = _admin_headers()
    r = client.get("/api/v1/admin/usuarios", headers=admin)
    assert r.status_code == 200, r.text
    usuarios = r.json()
    assert any(u["username"] == username for u in usuarios)
    assert all({"id", "username", "full_name", "role"} <= set(u) for u in usuarios)


def _register_headers() -> tuple[str, dict[str, str]]:
    # HU23: el registro exige admin; el helper usa el token sembrado
    from helpers import registrar

    return registrar("medico")
