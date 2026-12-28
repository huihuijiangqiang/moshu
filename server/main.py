"""
FastAPI 应用入口
"""

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path

from alembic.config import Config as AlembicConfig
from alembic.script import ScriptDirectory
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

try:  # Keep health/liveness endpoints importable in minimal test images.
    import redis.asyncio as redis
except ModuleNotFoundError:  # pragma: no cover - production dependencies include redis
    redis = None

from api import (
    adaptations,
    admin,
    agent,
    auth,
    billing,
    browser_auth,
    chapter_chunks,
    chapters,
    codex,
    consistency,
    deconstruct,
    exports,
    generate,
    manuscript_review,
    model_configs,
    naturalization,
    orgs,
    outlines,
    production_jobs,
    projects,
    provenance,
    reviews,
    scenes,
    story_hooks,
    styles,
    tasks,
    text_replacement,
    tools,
    usage,
)
from config import settings
from db.session import engine


def _migration_head() -> str:
    config = AlembicConfig(str(Path(__file__).with_name("alembic.ini")))
    return ScriptDirectory.from_config(config).get_current_head()


MIGRATION_HEAD = _migration_head()


@asynccontextmanager
async def lifespan(app: FastAPI):
    """应用生命周期管理"""
    # 启动时
    print("Moshu server starting...")
    yield
    # 关闭时
    print("Moshu server stopped")


app = FastAPI(
    title="墨枢 API",
    description="AI 网文写作平台后端",
    version="0.1.0",
    lifespan=lifespan,
    # Interactive API documentation is useful in local development but exposes
    # the entire route/schema surface in production.  Production deployments
    # set DEBUG=false; keep the endpoints available only for explicit local
    # debugging instead of relying on a reverse-proxy rule to hide them.
    docs_url="/docs" if settings.debug else None,
    redoc_url="/redoc" if settings.debug else None,
    openapi_url="/openapi.json" if settings.debug else None,
)

@app.exception_handler(RequestValidationError)
async def safe_validation_errors(_request: Request, exc: RequestValidationError):
    """Do not echo a form, secret, or manuscript when request validation fails."""
    return JSONResponse(
        status_code=422,
        content={"detail": [
            {key: item[key] for key in ("type", "loc", "msg") if key in item}
            for item in exc.errors()
        ]},
    )


# CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/")
async def root():
    """健康检查"""
    return {
        "status": "ok",
        "service": "moshu-server",
        "version": app.version,
        "revision": settings.build_revision,
    }


@app.get("/health")
async def health():
    """健康检查端点"""
    return {"status": "healthy", "revision": settings.build_revision}


@app.get("/health/ready")
async def readiness():
    """依赖就绪检查，用于容器探针和发布验收。

    ``/health`` 只表示 Web 进程存活；此端点会实际探测 PostgreSQL 与 Redis，
    并在任一依赖不可用时返回 503，避免流量被导向尚未完成迁移或无法排队任务的实例。
    错误只返回分类后的状态，不泄露连接串、凭据或异常堆栈。
    """
    checks: dict[str, str] = {}
    try:
        async def check_database() -> str | None:
            async with engine.connect() as connection:
                migration_result = await connection.execute(text("SELECT version_num FROM alembic_version"))
            return migration_result.scalar_one_or_none()

        migration_version = await asyncio.wait_for(
            check_database(), timeout=settings.health_check_timeout_seconds,
        )
        checks["postgres"] = "ok"
        checks["migrations"] = "ok" if migration_version == MIGRATION_HEAD else "outdated"
    except Exception:
        checks["postgres"] = "failed"
        checks["migrations"] = "unknown"

    if redis is None:
        checks["redis"] = "failed"
    else:
        client = None
        try:
            client = redis.from_url(settings.redis_url, decode_responses=True)
            await asyncio.wait_for(client.ping(), timeout=settings.health_check_timeout_seconds)
            checks["redis"] = "ok"
        except Exception:
            checks["redis"] = "failed"
        finally:
            if client is not None:
                try:
                    await client.aclose()
                except Exception:
                    # A failed close must not turn a useful 503 into a 500.
                    pass

    ready = all(value == "ok" for value in checks.values())
    payload = {
        "status": "ready" if ready else "not_ready",
        "revision": settings.build_revision,
        "checks": checks,
    }
    return JSONResponse(status_code=200 if ready else 503, content=payload)


# 已实现路由
app.include_router(auth.router, prefix="/auth", tags=["认证"])
app.include_router(browser_auth.router, prefix="/auth/browser", tags=["浏览器会话"])
app.include_router(exports.router, prefix="/projects", tags=["导出与备份"])
app.include_router(projects.router, prefix="/projects", tags=["项目"])
app.include_router(chapters.router, prefix="/chapters", tags=["章节"])
app.include_router(chapter_chunks.router, prefix="/projects", tags=["正文索引"])
app.include_router(outlines.router, prefix="/chapters", tags=["章纲"])
app.include_router(consistency.router, prefix="/consistency", tags=["一致性"])
app.include_router(deconstruct.router, prefix="/analysis", tags=["拆书分析"])
app.include_router(codex.router, prefix="/codex", tags=["设定库"])
app.include_router(adaptations.router, tags=["漫剧改编"])
app.include_router(production_jobs.router, tags=["漫剧出图"])
app.include_router(generate.router, prefix="/generate", tags=["生成"])
app.include_router(manuscript_review.router, prefix="/generate", tags=["生成"])
app.include_router(model_configs.router, prefix="/account", tags=["模型配置"])
app.include_router(admin.router, prefix="/admin", tags=["管理"])
app.include_router(orgs.router, prefix="/orgs", tags=["组织"])
app.include_router(usage.router, prefix="/usage", tags=["用量"])
app.include_router(billing.router, prefix="/billing", tags=["收费与积分"])
app.include_router(styles.router, tags=["风格档"])
app.include_router(provenance.router, tags=["AI 来源"])
app.include_router(naturalization.router, tags=["自然化审查"])
app.include_router(text_replacement.router, prefix="/projects", tags=["全书校订"])
app.include_router(tools.router, prefix="/projects", tags=["写作工具"])
app.include_router(reviews.router, prefix="/reviews", tags=["章节审稿"])
app.include_router(scenes.router, tags=["场景卡片"])
app.include_router(story_hooks.router, tags=["章尾悬念"])
app.include_router(agent.router, prefix="/agent", tags=["AI 助手"])
app.include_router(tasks.router, prefix="/tasks", tags=["任务中心"])
