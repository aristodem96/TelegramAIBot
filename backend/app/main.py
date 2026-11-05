from fastapi import FastAPI
from sqlalchemy import text

from app.db.session import SessionFactory

app = FastAPI(title="TelegramAIBot API")


@app.get("/health")
async def health() -> dict[str, str]:
    async with SessionFactory() as session:
        await session.execute(text("SELECT 1"))
    return {"status": "ok"}
