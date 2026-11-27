# 电商客服 Agent

当前为第 3 版。调试后台或其他 HTTP 客户端可以向 `POST /chat` 发送问题，后端返回客服回复、公开执行摘要和会话状态。

## 版本演进

### 第 1 版 · 模型接入

- **主要内容**　用 Python 脚本调用聊天模型。将客服指令放入 `system` 消息，将示例问题放入 `user` 消息，提取回复正文并在终端显示。
- **本版变化**　建立项目的第一条模型调用链路，验证从组装消息到读取回复的全过程。入口是 `code/main.py`。

### 第 2 版 · 聊天接口

- **主要内容**　将模型调用封装成 FastAPI 的 `POST /chat` 服务。接口接收用户问题、会话 ID 和运行时身份字段，返回 `answer` 与 `session_state`。
- **相比第 1 版**　调用入口从终端示例扩展到 HTTP，调试后台可以发送任意用户问题。新增请求与响应校验、`/health`、`/capabilities` 和按 `session_id` 保存的进程内消息计数。此时 `llm_client.py` 接收用户问题字符串，并在内部组装模型消息。

### 第 3 版 · LLM 客服边界

- **主要内容**　让模型按电商客服身份回答，并在接口响应中公开回答来源和业务能力边界。当前回答来源标记为 `llm_only`，活动规则、订单物流、退款政策和业务工具尚未接入。
- **相比第 2 版**　客服 Prompt 移到 Agent 层，由 `build_customer_service_messages()` 组装 `system` 和 `user` 消息。模型客户端接收完整的 `messages` 列表，负责发送请求和提取回复。聊天请求新增 `reasoning_view` 和 `debug`，供调试接口承载观察选项。
- **如何观察**　`POST /chat` 新增后端生成的固定公开摘要 `reasoning_summary`，并在 `session_state.llm_customer_boundary` 中返回能力状态。`GET /capabilities` 声明支持公开摘要。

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
- [健康检查](http://localhost:8000/health) 应返回 `{"status":"ok","lesson":"03"}`。
- [API 文档](http://localhost:8000/docs) 可直接发送聊天请求。
- [能力声明](http://localhost:8000/capabilities) 供调试后台显示当前课程支持的功能。

如果课程后端已占用 `8000`，先停止那个后端，再运行本项目。

## 验证聊天接口

打开 API 文档，展开 **POST /chat → Try it out**，粘贴以下请求，再点 **Execute**。

```json
{
  "session_id": "demo-03",
  "runtime_user_id": "U1001",
  "runtime_member_level": "gold",
  "user_message": "我收到的杯子有裂纹，申请售后要准备什么？"
}
```

正常响应为 HTTP `200`，包含原来的 `session_id`、模型回复 `answer`、固定的后端执行摘要 `reasoning_summary` 和 `session_state`。在 `session_state.llm_customer_boundary` 中可以看到 `answer_source` 为 `llm_only`，活动规则、订单物流、退款政策和业务工具均为 `not_connected`。在同一服务进程中，用同一个 `session_id` 再发一条消息，`session_state.message_count` 应增加 1。删除必填的 `user_message` 后发送，预期得到 `422`。

计数保存在进程内，重启服务后从头开始。模型调用只使用当前的用户消息和系统提示词。会员等级等运行时字段在响应状态中供调试观察。第 3 版可以生成客服话术，具体活动、订单和退款结论仍需要业务系统核实。调试后台可在 Network → chat → Response 查看公开摘要。GET /capabilities 声明支持 `reasoning_summary`，模型 Reasoning 按钮仍按 `reasoning_content` 的能力声明置灰。

## 代码结构

| 文件 | 职责 |
| --- | --- |
| `code/main.py` | 组装 FastAPI 应用，启动聊天服务。 |
| `code/api/routes.py` | 注册 `/chat`、`/health` 和 `/capabilities`。 |
| `code/api/schemas.py` | 定义聊天请求和响应的字段。 |
| `code/agents/customer_service_agent.py` | 组装客服消息、调用模型并返回公开摘要和会话状态。 |
| `code/models/llm_client.py` | 把 Agent 组装好的消息发给模型，提取回复文字。 |
| `code/config/settings.py` | 读取模型环境配置与能力声明。 |
