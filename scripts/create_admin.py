"""Create the first administrator.
Usage (from the backend folder):  python ../scripts/create_admin.py you@company.com "Your Name"
The password is asked interactively and is never stored in a file."""
import getpass
import sys

sys.path.insert(0, ".")
from sqlalchemy import select  # noqa: E402

from app.core.security import hash_password  # noqa: E402
from app.db.models import User  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402

if len(sys.argv) != 3:
    sys.exit('Usage: python ../scripts/create_admin.py EMAIL "FULL NAME"')
email, name = sys.argv[1].lower(), sys.argv[2]
password = getpass.getpass("Password (min 10 characters): ")
if len(password) < 10:
    sys.exit("Password too short")
with SessionLocal() as db:
    if db.scalar(select(User).where(User.email == email)):
        sys.exit("That email already exists")
    db.add(User(email=email, name=name, role="admin", password_hash=hash_password(password)))
    db.commit()
print(f"Administrator {email} created.")
