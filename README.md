# 电商客服 Agent

当前为第 6 版，使用 Prompt Registry 按意图选择规则片段，再通过 Prompt Template 组装模型消息。调试后台或其他 HTTP 客户端可以向 `POST /chat` 发送问题，后端返回客服回复、结构化意图、公开执行摘要和会话状态。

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

### 第 4 版 · 结构化输出与意图识别

- **本版变化**　先识别用户意图，再按意图和客服边界生成回复。高置信规则结果直接采用，规则拿不准时尝试分类模型。分类失败时将意图标为 `unknown`。
- **如何观察**　`intent_result.source` 记录意图来源。规则直出为 `rules`，模型分类为 `classifier`，分类兜底为 `rules_fallback`。`session_state.model_answer` 记录最终回复及其生成状态。

### 第 5 版 · Prompt 边界与全量规则注入

- **本版变化**　用关键词划分粗意图。system 消息指定客服身份、事实优先级和承诺边界，user 消息包含用户原话和全部内置规则。规则文档由 Python 中的 PolicyDocument 条目模拟。
- **如何观察**　在 session_state.prompt_context 中查看文档数量、估算 token 和新旧规则冲突线索。冲突检测按关键词记录线索。当前规则优先的要求交给模型执行。

### 第 6 版 · Prompt 模板与注册表

- **相比第 5 版**　将规则正文和适用意图、启用状态、优先级放入 `code/prompt_registry.json`。每轮先判断粗意图，再筛选已启用且适用的片段，按优先级降序拼入系统消息。用户原话和运行时用户事实放入用户消息。
- **如何观察**　`session_state.prompt_registry` 记录模板名称、选中片段、各自优先级和停用片段。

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
- [健康检查](http://localhost:8000/health) 应返回 `{"status":"ok","lesson":"06"}`。
- [API 文档](http://localhost:8000/docs) 可直接发送聊天请求。
- [能力声明](http://localhost:8000/capabilities) 供调试后台显示当前课程支持的功能。

如果课程后端已占用 `8000`，先停止那个后端，再运行本项目。

## 验证聊天接口

打开 API 文档，展开 **POST /chat → Try it out**，粘贴以下请求，再点 **Execute**。

```json
{
  "session_id": "demo-06",
  "runtime_user_id": "U1001",
  "runtime_member_level": "gold",
  "user_message": "我是金卡，买降噪耳机活动能不能叠加会员券？"
}
```

模型配置可用时，该请求应返回 HTTP `200`，意图为 `promotion_consult`。

- `answer` 是客服回复。观察回复是否以当前活动规则和结算页为准，避免承诺优惠可叠加。
- `session_state.prompt_registry.selected_fragment_ids` 包含 `promotion-current-audio-rule`，其优先级 `80` 排在通用规则的 `90` 和 `40` 之间。
- `session_state.prompt_registry.disabled_fragment_ids` 包含停用的旧活动片段 `legacy-promo-2024-note`。
- 使用同一 `session_id` 再发一条消息，`session_state.message_count` 应增加 1。

也可以在调试后台打开「Prompt Registry」观察上述字段。实际订单查询和售后办理需要业务系统支持。

## 代码结构

| 文件 | 职责 |
| --- | --- |
| `code/main.py` | 组装 FastAPI 应用，启动聊天服务。 |
| `code/api/routes.py` | 注册 `/chat`、`/health` 和 `/capabilities`。 |
| `code/api/schemas.py` | 定义聊天接口与 Prompt 片段的数据结构。 |
| `code/agents/customer_service_agent.py` | 编排粗意图识别、片段选择、Prompt 渲染和模型请求。 |
| `code/prompt_registry.json` | 保存客服规则片段及其启用状态、适用意图和优先级。 |
| `code/prompts/loader.py` | 加载和筛选规则片段，再渲染模型消息。 |
| `code/models/llm_client.py` | 发送模型消息并提取回复。 |
| `code/config/settings.py` | 定位注册表，读取模型环境配置与能力声明。 |
