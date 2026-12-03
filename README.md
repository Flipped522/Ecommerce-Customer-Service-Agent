# 电商客服 Agent

当前为第 18 版。Agent 通过 LangChain Tool Calling 查询实时业务事实，并记录每次工具调用的参数和执行结果。稳定规则问题继续使用带版本知识索引的 Hybrid RAG。

## 版本演进

### 第 1 版 · 模型接入

- **解决的问题**　先验证客服模型能完成一次问答。
- **实现方式**　入口脚本组装系统指令和示例问题，请求聊天模型后提取第一条候选的回复正文。

以下为简化代码片段。

```python
messages = [
    {"role": "system", "content": customer_service_prompt},
    {"role": "user", "content": question},
]
```

### 第 2 版 · 聊天接口

- **解决的问题**　固定在脚本里的问题无法由前端动态提交。
- **实现方式**　FastAPI 提供 `POST /chat`，用请求模型校验会话 ID、用户身份和问题，再交给 Agent 处理。后端按 `session_id` 在进程内计数。

### 第 3 版 · LLM 客服边界

- **解决的问题**　客服回复需要明确自己掌握哪些业务事实。
- **实现方式**　Agent 把客服身份与能力边界写入系统消息，同时在响应中公开 `llm_only` 来源和能力摘要。订单、物流与退款等事实需要后续接入业务数据。

### 第 4 版 · 结构化输出与意图识别

- **解决的问题**　订单、退款和促销等问题需要可供程序使用的意图标签。
- **实现方式**　先应用关键词规则，规则难以确定时请求分类模型。响应通过 `intent_result.source` 记录分类来源，无法判断时可回退到 `unknown`。

### 第 5 版 · Prompt 边界与全量规则注入

- **解决的问题**　模型缺少具体条款时容易自行补全时效、资格和承诺。
- **实现方式**　将内置规则和用户原话一同送给模型，并在系统指令中约束事实优先级。规则全量注入，随着文档增加，每轮上下文也会增长。

### 第 6 版 · Prompt 模板与注册表

- **解决的问题**　不同问题共享整套规则，会携带大量无关文本。
- **实现方式**　把提示词片段移到 JSON 注册表，按启用状态和适用意图筛选，再按优先级降序拼装。业务规则可以独立于 Agent 编排维护。

以下为简化代码片段。

```python
selected = [
    fragment for fragment in fragments
    if fragment.enabled
    and ("all" in fragment.applies_to or intent in fragment.applies_to)
]
selected = sorted(selected, key=lambda fragment: fragment.priority, reverse=True)
```

### 第 7 版 · Token 与成本观察

- **解决的问题**　提示词变长后，需要量化一次请求的 Token 用量和费用。
- **实现方式**　优先使用模型平台返回的 `usage`，缺失时按文本估算。输入和输出按各自的每千 Token 单价计费，并在响应中标明用量来源。

以下为简化代码片段。

```python
input_cost = prompt_tokens / 1000 * input_price_per_1k
output_cost = answer_tokens / 1000 * output_price_per_1k
```

### 第 8 版 · 基础 RAG

- **解决的问题**　同一个意图下的问题可能需要不同条款，按场景选模板仍会带入多余规则。
- **实现方式**　将业务规则放入 Markdown 知识库，按问题关键词和粗意图挑选最多两条有效知识，把命中正文交给模型。

### 第 9 版 · 文档切片与元数据

- **解决的问题**　整篇文档太长，命中一条规则时也很难定位出处。
- **实现方式**　先按 Markdown 二级标题拆章节，再按字符切片。默认片段大小 160 字符、重叠 32 字符。片段保留来源、标题、编号和元数据，重叠可减少规则在切片边界被截断的影响。

### 第 10 版 · Embedding 与向量检索

- **解决的问题**　关键词依赖词面重合，用户换一种问法可能漏掉相关规则。
- **实现方式**　用 Embedding 将问题和知识片段转成向量，片段向量缓存在进程内。按余弦相似度筛选候选，默认阈值为 0.28，最多取两条。

以下为简化代码片段。

```python
eligible = [hit for hit in candidates if hit.score >= threshold]
hits = sorted(eligible, key=lambda hit: hit.score, reverse=True)[:top_k]
```

### 第 11 版 · RAG 引用来源

- **解决的问题**　只有命中 ID 和分数时，调用方难以拿到支持回答的原文。
- **实现方式**　后端将本轮命中转换为 `citations`，返回文件路径、片段编号、相似度和原文。同一批片段也用于构建模型消息。阈值上调为 0.30。零命中的寒暄返回固定话术，其他零命中问题给出无可靠依据的提示。纯问候有检索命中时仍可能带引用。

以下为简化代码片段。

```python
citations = build_citations(hits)
if hits:
    messages = render_cited_rag_messages(request, intent, hits)
    # 模型调用使用这组消息。
```

### 第 12 版 · RAG 质量检查与低置信兜底

- **候选检索**　相似度达到 `0.20` 的片段可以进入候选，按分数降序取前 2 条。
- **回答门槛**　没有候选或最高分低于 `0.68` 时，清空用于回答的片段及引用。普通寒暄可走固定问候，其余证据不足的问题请用户补充信息，涉及售后争议时建议转人工。
- **固定用例**　用金卡优惠和八天退货核对预期片段，用机票酒店问题核对兜底。每轮重新计算并返回摘要，聊天输入本身的检索状态在 `session_state.rag`。

### 第 13 版 · 查询改写

- **归一化与补词**　将「那个耳机活动还能叠券吗？」中的口语转换为检索词，并按意图和已知会员信息补充活动及优惠条件。
- **两次检索**　原话检索用于对照，改写后检索使用同一份知识向量。相似度达到 0.20 的候选取前两条，最高分达到 0.50 才使用检索结果回答。
- **证据与引用**　通过检查的片段用于组装模型提示词和引用。证据不足时请用户补充信息，引用为空。本版的低置信判断按改写后的检索结果执行。

### 第 14 版 · 候选重排

两路向量召回按片段 ID 去重，保留较高的向量分，最多取 4 条候选重排。重排后最高分达到 0.50 时，取前 2 条生成引用。低于门槛时返回空引用并请用户补充信息。

### 第 15 版 · Hybrid RAG

检索前先识别场景并生成检索计划。向量路按余弦相似度找语义相近的片段，关键词路用简化的 BM25 风格规则匹配具体词。两路结果按片段 ID 去重，取较高一路的分数，再叠加场景和有效期权重。最多保留 2 条，最高最终分达到 0.34 时将入选片段用于引用和回答。证据不足时返回空引用并请用户补充信息。

### 第 16 版 · 索引更新与检索缓存

在混合检索上增加带版本的内存知识索引。重建索引时清空检索缓存。实时订单、物流、库存和退款进度问题会跳过知识检索与缓存，提示需要业务工具核验。

### 第 17 版 · 实时事实与业务接口

Agent 先判断本轮需要稳定知识还是实时业务事实。查订单时优先匹配请求携带的当前用户订单列表，未命中时向电商后端补查。查物流时，在确认订单后继续请求物流接口。模型根据查到的事实组织回复，本版由 Python 代码直接发起业务查询。

### 第 18 版 · Tool Calling

实时查询进入工具调用分支后，模型根据工具契约提出工具名和参数，后端校验参数与订单归属并执行只读查询。执行结果交回模型组织回答。调试后台通过 `tool_calls` 显示 Action 和 Observation。

## 核心代码

1. [工具契约](code/tools/contracts.py) 声明物流、商品和退款状态工具的名称、用途和必填参数。
2. [LangChain 工具包装](code/tools/langchain_tools.py) 将契约转成 `StructuredTool`，把模型给出的参数与本轮请求一起交给执行层。
3. [工具执行](code/tools/tool_runtime.py) 校验工具名和参数，按 `runtime_user_id` 核对订单归属，再通过 [电商客户端](code/integrations/ecommerce_client.py) 查只读事实。退款状态分支读取订单状态。
4. [客服编排](code/agents/customer_service_agent.py) 通过 `create_agent` 执行工具调用循环，按调用 ID 将 Action 和 Observation 配对。
5. [响应结构](code/api/schemas.py) 定义 `tool_calls`，供调试后台显示工具名、参数和执行结果。
6. [知识索引与缓存](code/rag/index_cache.py) 和 [混合检索](code/rag/hybrid_retrieval.py) 为稳定规则问题提供检索结果和引用。

## 本地运行

在本项目根目录启动 MySQL 和 Java 电商后端。Compose 使用项目自己的 MySQL 数据卷，Java 后端会初始化课程演示数据。

```powershell
docker compose -f docker-compose.infra.yml up -d --build mysql ecommerce-service
```

在同一个项目根目录启动 Python Agent。课程参考环境为 Python 3.13。

```powershell
python -m pip install -r code/requirements.txt
$env:AGENT_OPENAI_API_KEY = "替换为你的模型服务 API Key"
$env:NO_PROXY = "127.0.0.1,localhost"
python code/main.py
```

`NO_PROXY` 让 Python 直接访问本机服务。启动 Agent 前，可以先打开下方电商后端健康检查，确认返回 `UP`。本项目的 Compose 默认把电商后端映射到 `127.0.0.1:18081`，Python Agent 默认使用同一地址。如果在 Compose 的 `.env` 设置了 `ECOMMERCE_PORT`，请同步修改 Python 的 `AGENT_ECOMMERCE_BASE_URL`。如果 Compose 的 `.env` 设置了 `AGENT_SERVICE_AUTH_TOKEN`，Python 的 `AGENT_ECOMMERCE_SERVICE_TOKEN` 应设置成同一个值。默认模型服务为硅基流动，聊天模型为 `Qwen/Qwen3-8B`，Embedding 模型为 `Qwen/Qwen3-Embedding-4B`。可以将模型配置放在项目根目录的 `course.env`，或通过 `AGENT_COURSE_ENV` 指向已有配置文件。

## 启动后访问链接

- [课程调试后台](http://localhost:5173/) 由原课程仓库的独立调试前端提供。使用该前端时，在其 `frontend/.env.local` 里把 `VITE_ECOMMERCE_BASE_URL` 指向 `http://127.0.0.1:18081`，然后重启 Vite。
- [Agent 健康检查](http://localhost:8000/health) 应返回 `status: ok` 和 `lesson: "18"`。
- [Agent API 文档](http://localhost:8000/docs) 可调用 `POST /chat`。
- [电商后端健康检查](http://127.0.0.1:18081/actuator/health) 和 [电商管理后台](http://127.0.0.1:18081/admin/) 由本项目的 Compose 服务提供。

## 验证聊天接口

在调试后台选择演示用户 `U1003`，发送例如「帮我查一下 SO20260423100000007-a1000007 的物流」，并根据本地数据替换订单号。在「本轮工具调用」中查看 `get_order_logistics`、订单号和执行结果。直接调用 `POST /chat` 时，展开 `tool_calls[].action` 和 `tool_calls[].observation`。用「电子发票通常多久能准备好？」可以观察稳定知识的 `citations` 和检索缓存。

## 代码结构

| 路径 | 职责 |
| --- | --- |
| `code/main.py`、`code/api/`、`code/config/` | 应用装配、HTTP 接口、数据结构与配置 |
| `code/agents/` | 客服编排、工具调用循环与稳定知识分流 |
| `code/tools/`、`code/integrations/` | 工具契约、包装、执行、用户上下文与电商 API |
| `code/models/`、`code/embeddings/`、`code/rag/` | 模型调用、向量生成、知识检索和索引缓存 |
| `code/agent_capabilities.json`、`code/knowledge_chunks.json` | 能力声明与规则知识片段 |
| `code/course_runtime/`、`code/requirements.txt` | 本地日志模块与 Python 依赖 |
| `ecommerce-backend/`、`docker-compose.infra.yml` | Java 电商 API、管理后台源码和 MySQL 容器配置 |
