"""第 22 课后端入口。"""

from __future__ import annotations

from pathlib import Path

from course_runtime.course_logging import configure_course_logging, course_access_log_enabled
configure_course_logging(Path(__file__).resolve().parent)

import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from agents.customer_service_agent import Lesson22Agent
from api.routes import create_router


def create_app() -> FastAPI:
    """创建 FastAPI 应用并挂载第 22 课路由。"""
    app = FastAPI(title="Lesson 22 Xiaozhe Agent Tool RAG Product Answer")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(create_router(lambda: agent))
    return app


agent = Lesson22Agent()
app = create_app()


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8000, access_log=course_access_log_enabled(), log_config=None)
