# 电商客服 Agent · 第 2 课聊天服务

这个电商客服原型把第 1 课的模型调用封装成了 `POST /chat`。调试后台或其他 HTTP 客户端可以发送用户问题，后端调用模型，并返回回复和会话状态。

## 本地运行

在项目根目录打开 PowerShell。课程参考环境为 Python 3.13。

```powershell
python -m pip install -r code/requirements.txt
$env:AGENT_OPENAI_API_KEY = "替换为你的模型服务 API Key"
python code/main.py
```

默认使用硅基流动的接口和 `Qwen/Qwen3-8B` 模型。切换模型服务时，可以设置 `AGENT_OPENAI_BASE_URL` 和 `AGENT_OPENAI_MODEL`。也可以沿用项目根目录的 `course.env`，或通过 `AGENT_COURSE_ENV` 指向已有配置文件。请将真实 Key 保存在本地。

## 启动后访问链接

- [课程调试后台](http://localhost:5173/) 由原课程仓库的前端提供，需要单独运行。默认连接本项目的 `http://localhost:8000`。
- [健康检查](http://localhost:8000/health) 应返回 `{"status":"ok","lesson":"02"}`。
- [API 文档](http://localhost:8000/docs) 可直接发送聊天请求。
- [能力声明](http://localhost:8000/capabilities) 供调试后台显示当前课程支持的功能。

如果课程后端已占用 `8000`，先停止那个后端，再运行本项目。

## 验证聊天接口

打开 API 文档，展开 **POST /chat → Try it out**，粘贴以下请求，再点 **Execute**。

```json
{
  "session_id": "demo-02",
  "runtime_user_id": "U1001",
  "runtime_member_level": "gold",
  "user_message": "我收到的杯子有裂纹，申请售后要准备什么？"
}
```

正常响应为 HTTP `200`，包含原来的 `session_id`、模型回复 `answer`，以及 `session_state`。在同一服务进程中，用同一个 `session_id` 再发一条消息，`session_state.message_count` 应增加 1。删除必填的 `user_message` 后发送，预期得到 `422`。

计数保存在进程内，重启服务后从头开始。模型调用只使用当前的用户消息和系统提示词。会员等级等运行时字段在响应状态中供调试观察。本课范围是基础聊天，订单查询、退款和多轮记忆属于后续能力。

## 代码结构

| 文件 | 职责 |
| --- | --- |
| `code/main.py` | 组装 FastAPI 应用，启动聊天服务。 |
| `code/api/routes.py` | 注册 `/chat`、`/health` 和 `/capabilities`。 |
| `code/api/schemas.py` | 定义聊天请求和响应的字段。 |
| `code/agents/customer_service_agent.py` | 按会话计数、调用模型、组装回复。 |
| `code/models/llm_client.py` | 把当前问题发给模型，提取回复文字。 |
| `code/config/settings.py` | 读取模型环境配置与能力声明。 |
