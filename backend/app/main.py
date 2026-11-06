from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.routing import APIRoute
from sqlalchemy import text

from app.api.errors import register_exception_handlers
from app.api.v1 import router as api_v1
from app.core.config import get_settings
from app.db.session import SessionFactory


def _operation_id(route: APIRoute) -> str:
    """The function name is the operationId: the generated TS client gets names like `listAccounts`."""
    return route.name


def create_app() -> FastAPI:
    settings = get_settings()
    prod = settings.app_env == "prod"
    app = FastAPI(
        title="TelegramAIBot API",
        version="1",
        generate_unique_id_function=_operation_id,
        docs_url=None if prod else "/docs",
        redoc_url=None,
        openapi_url=None if prod else "/openapi.json",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,  # the refresh token travels in an httpOnly cookie (step 4.1)
        allow_methods=["*"],
        allow_headers=["*"],
    )
    register_exception_handlers(app)
    app.include_router(api_v1)

    @app.get("/health", include_in_schema=False)
    async def health() -> dict[str, str]:
        async with SessionFactory() as session:
            await session.execute(text("SELECT 1"))
        return {"status": "ok"}

    return app


app = create_app()
