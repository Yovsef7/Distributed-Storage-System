import os
import hashlib
os.environ['SERVICE']='auth'
from app.main import digest, password, uid
import uuid

def test_digest():
    assert digest(b'abc')==hashlib.sha256(b'abc').hexdigest()

def test_password_salt():
    assert password('StrongPass123','00'*16)!=password('StrongPass123','11'*16)
    assert password('StrongPass123','00'*16)==password('StrongPass123','00'*16)

def test_uuid():
    assert str(uuid.UUID(uid()))
