"""组装并启动第 3 课聊天服务。"""

import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from agents.customer_service_agent import Lesson03Agent
from api.routes import create_router


agent = Lesson03Agent()


def create_app() -> FastAPI:
    """组装第 03 课 FastAPI 应用，保持入口层只做服务装配。"""

    app = FastAPI(title="Lesson 03 Xiaozhe Agent LLM Customer Boundary")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    # 课程重点：main.py 现在只负责组装应用；路由通过 provider 读取当前 Agent，方便测试替换。
    app.include_router(create_router(lambda: agent))
    return app


app = create_app()


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8000)
