"""Crea/restablece el admin por defecto admin/admin12345 (dev local).

Los tests unitarios crean admins aleatorios (adm_*), por lo que
_seed_admin() detecta 'que ya hay un admin' y no siembra el usuario
por defecto. Este script garantiza su existencia para pruebas E2E.
"""
from core.database import SessionLocal
from core.security import hash_password
from models.user import User

db = SessionLocal()
try:
    admin = db.query(User).filter(User.username == "admin").first()
    if admin is None:
        db.add(
            User(
                username="admin",
                full_name="Administrador ScribeMed",
                hashed_password=hash_password("admin12345"),
                role="admin",
            )
        )
        db.commit()
        print("OK: usuario 'admin' creado con contrasena admin12345")
    else:
        admin.hashed_password = hash_password("admin12345")
        admin.role = "admin"
        db.commit()
        print("OK: contrasena de 'admin' restablecida a admin12345")
finally:
    db.close()
