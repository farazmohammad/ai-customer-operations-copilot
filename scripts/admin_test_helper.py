import asyncio
import secrets

from uuid import UUID, uuid4

from sqlalchemy import delete

from app.database.models import User

from app.database.session import SessionLocal

from app.core.jwt_security import create_access_token

from app.core.password_security import hash_password


async def create_test_admin():

    admin_id = uuid4()

    password_hash = await asyncio.to_thread(
        hash_password,
        secrets.token_urlsafe(32),
    )

    async with SessionLocal() as db:

        async with db.begin():

            db.add(
                User(
                    id=admin_id,
                    email=f"{admin_id.hex}-test-admin@example.com",
                    password_hash=password_hash,
                    role="admin",
                    customer_id=None,
                    is_active=True,
                )
            )

    return str(admin_id)


def admin_headers(admin_id):

    token = create_access_token(
        UUID(str(admin_id))
    )

    return {
        "Authorization": f"Bearer {token}"
    }


async def cleanup_test_admins(admin_ids):

    ids = [
        UUID(str(admin_id))
        for admin_id in admin_ids
        if admin_id is not None
    ]

    if not ids:
        return

    async with SessionLocal() as db:

        async with db.begin():

            await db.execute(
                delete(User).where(
                    User.id.in_(ids)
                )
            )
