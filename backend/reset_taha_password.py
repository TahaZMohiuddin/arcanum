import asyncio
from sqlalchemy import select
from app.database import AsyncSessionLocal
from app.models import User
from app.auth import hash_password

NEW_PASSWORD = "password123"

async def reset():
    async with AsyncSessionLocal() as db:
        result = await db.execute(select(User).where(User.username == "taha"))
        user = result.scalar_one_or_none()
        if not user:
            print("No user named 'taha' found.")
            return
        user.hashed_password = hash_password(NEW_PASSWORD)
        await db.commit()
        print(f"Password reset for 'taha' (id={user.id})")

asyncio.run(reset())
