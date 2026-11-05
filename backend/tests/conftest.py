import os

from cryptography.fernet import Fernet

os.environ.setdefault("APP_ENV", "test")
os.environ["SESSION_ENCRYPTION_KEY"] = Fernet.generate_key().decode()
os.environ.setdefault("JWT_SECRET", "test-secret")
