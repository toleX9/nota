from app.core.database import SessionLocal
from app.models.user import User

db = SessionLocal()
u = User(email="testdb@example.com", password_hash="test")
db.add(u)
db.commit()
db.refresh(u)
print("Inserted user ID:", u.id)

u_find = db.query(User).filter_by(id=u.id).first()
print("Found user:", u_find is not None)

db.close()

import sqlite3
conn = sqlite3.connect("nota.db")
print("Raw count:", conn.execute("SELECT count(*) FROM users").fetchone())
