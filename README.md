# 电商客服 Agent

当前为第 20 版：工具先返回内部 `ToolResult`，后端将其筛选、摘要为 `Observation`，再由真实模型基于整理后的事实组织回答。订单、物流和商品事实来自电商后端或当前用户运行时上下文；稳定规则继续走 Hybrid RAG 与 citations。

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

### 第 19 版 · 澄清机制

用户没有提供订单号时，模型先识别目标工具与缺失参数。后端按工具契约重新计算必填字段，并优先用当前页面关联订单补齐订单号；页面没有关联订单、当前请求的订单上下文只有一笔时，可以使用那笔订单。仍缺参数时返回结构化追问。用户提供月份时，先筛选当前用户订单候选，多笔候选交给用户确认。

这一版将工具流程拆为 `ClarificationPlan → 后端校验 → ToolAction → ToolObservation`，便于观察澄清发生的位置。需要澄清时保留确定性问题，具备工具结果后由模型基于事实组织回复。规划模型失败时，本轮停止生成工具动作并返回失败说明。

### 第 20 版 · ToolResult 与 Observation

工具取得的原始业务结果可能包含完整物流轨迹、运单号、订单明细或长商品描述。当前版本增加 Observation 治理层，按工具类型选择回答所需字段，构造摘要与关键事实，并记录 `omitted_fields` 和 `next_action`，控制进入模型上下文的工具数据。

本版按照第 20 课机制拆解代码实现。工具规划使用关键词规则、订单号提取和商品匹配；缺订单号时先追问，再执行只读查询。第 19 版的模型 `ClarificationPlan`、自动补齐页面订单号和按月份查询候选流程不再作为当前运行链路。历史版本说明保留用于理解演进。

## 核心代码

### 数据结构：从动作到回答依据

`code/api/schemas.py` 定义 `ToolAction`、`ToolResult`、`Observation` 和 `ToolCallRecord`。`ToolAction` 描述工具名与参数，`ToolResult.raw_payload` 保存内部原始返回，`Observation` 保存 `summary`、`facts`、`omitted_fields` 与 `next_action`。响应的工具记录包含动作和 Observation，不直接返回完整原始 payload。

### 工具规划与运行时上下文

`code/tools/planning.py` 通过 `classify_intent()` 识别实时业务意图，`extract_order_id()` 提取订单号，`pre_tool_clarification()` 在缺少订单号时生成追问，`plan_tool_action()` 将已知参数转换为工具动作。这里使用确定性规则，不调用模型生成工具计划。

`code/tools/runtime_context.py` 整理当前用户订单，生成澄清候选，并为工具执行查找目标订单。`public_runtime_context()` 只返回页面关联编号和订单数量等摘要。课程流程假设请求中的用户身份和订单上下文已由可信业务端校验；直接调用调试接口时，不能将客户端自报身份视为完整生产认证。

### 工具执行与真实业务接口

`code/tools/tool_runtime.py` 的 `execute_tool_action()` 执行物流、退款状态和商品库存查询。订单优先从当前用户上下文匹配，未找到时通过业务 API 查询；业务端返回的订单会核对用户归属。函数返回内部 `ToolResult`，物流结果可包含订单和完整物流对象。

`code/integrations/ecommerce_client.py` 封装电商 HTTP 请求、服务身份头及业务响应读取。当前项目默认访问 `http://127.0.0.1:18081`，与根目录 Compose 映射一致。退款状态工具仅观察订单状态，不创建退款申请，也不代表真实资金已退回。

### Observation：本版新增的治理层

`code/observability/observation.py` 中的 `build_observation()` 按状态和工具类型构造回答依据。物流成功时保留订单号、物流状态、承运方、最新轨迹及预计送达时间，省略完整 `events`、`trackingNo` 和 `exceptionReason`；没有物流时说明订单状态与数据缺失。商品查询保留 SKU、名称、当前价和库存，省略长描述等字段。错误结果转为明确摘要，并设置 `fallback_answer`。

`omitted_fields` 只是省略记录。实际筛选通过重新构造 `summary` 与 `facts` 完成；它是针对当前工具的字段规则，不是通用敏感信息检测器。最新轨迹等保留文本也不应被视为经过完整的 Prompt Injection 防护。

```python
tool_result = execute_tool_action(action, request) if action else None
observation = build_observation(tool_result) if tool_result else None
```

### 模型回答与备用话术

`code/models/answer_client.py` 的 `compose_grounded_answer()` 将包含 Observation 的安全事实序列化为模型消息。系统提示要求依据 Observation 回答，不补写省略字段或未知事实。缺参、没有 Observation、模型配置缺失或模型请求失败时使用确定性备用话术。

模型输入还包括计划动作、下一步动作和公开运行时摘要，不直接传入 `ToolResult.raw_payload`。通过 `session_state.model_answer.used_model` 与 `fallback_reason` 区分真实模型回答和备用回答；提示词约束本身不等于输出已经过独立安全校验。

### Agent 编排与接口入口

`code/agents/customer_service_agent.py` 的 `Lesson20Agent.chat()` 先区分稳定知识与实时业务问题。实时分支串联澄清、规划、执行、Observation 和模型回答，响应返回 `tool_calls`、`next_action` 与 `session_state.tool_calling`。调试状态只记录原始 payload 的顶层字段名。

`code/main.py` 创建 FastAPI 应用和 Agent；`code/api/routes.py` 提供 `/health`、`/capabilities` 和 `/chat`；`code/config/settings.py` 从项目根目录 `course.env` 或 `AGENT_COURSE_ENV` 指定位置读取配置；`code/agent_capabilities.json` 声明本版能力。`code/tools/contracts.py` 是课程占位模块，数据结构实际位于 `api/schemas.py`。

```text
POST /chat
  → 稳定知识：Hybrid RAG → citations → 回答
  → 实时业务：识别意图 → 检查参数
      → 缺订单号：返回 clarification，等待补充
      → 参数齐全：ToolAction → ToolResult → Observation → 模型回答
  → ChatResponse(tool_calls, next_action, session_state)
```

### 沿用的知识检索与日志

`code/rag/planning.py` 生成检索计划，`knowledge_base.py` 加载 `knowledge_chunks.json`，`index_cache.py` 管理索引与缓存，`hybrid_retrieval.py` 合并向量和关键词召回，`prompting.py` 构建引用及模型消息。`code/embeddings/client.py` 请求 Embedding，`code/models/llm_client.py` 生成稳定知识回答。RAG 证据通过 `citations` 表达，不伪装成工具 Observation。

`code/course_runtime/course_logging.py` 提供共享日志及工具执行观察，保留为项目内模块，支持直接运行 `python code/main.py`。

## 本地运行

在项目根目录启动 MySQL 和 Java 电商后端：

```powershell
docker compose -f docker-compose.infra.yml up -d --build mysql ecommerce-service
```

Agent 参考环境为 Python 3.13，建议使用项目自己的虚拟环境：

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r code/requirements.txt
$env:AGENT_OPENAI_API_KEY = "替换为你的模型服务 API Key"
$env:NO_PROXY = "127.0.0.1,localhost"
.\.venv\Scripts\python.exe code/main.py
```

已有可用虚拟环境时直接使用，不必重复创建。也可将模型配置放在项目根目录的 `course.env`，或用 `AGENT_COURSE_ENV` 指向已有文件。不要提交真实 Key。聊天模型默认 `Qwen/Qwen3-8B`，Embedding 默认 `Qwen/Qwen3-Embedding-4B`，模型平台默认使用硅基流动的 OpenAI 兼容接口。

电商服务映射到 `127.0.0.1:18081`。若修改 Compose 的 `ECOMMERCE_PORT`，同步设置 `AGENT_ECOMMERCE_BASE_URL`；若修改 `AGENT_SERVICE_AUTH_TOKEN`，Python 的 `AGENT_ECOMMERCE_SERVICE_TOKEN` 需使用相同值。

## 启动后访问链接

- [Agent 调试后台](http://localhost:5173/) 使用原课程仓库的独立前端；设置其 `frontend/.env.local` 中的 `VITE_AGENT_BASE_URL=http://localhost:8000`、`VITE_ECOMMERCE_BASE_URL=http://127.0.0.1:18081`，重启 Vite。切换前先确认 8000 没有被其他课程 Agent 占用。
- [Agent 健康检查](http://localhost:8000/health) 应返回 `{"status":"ok","lesson":"20"}`。
- [Agent API 文档](http://localhost:8000/docs) 可调用 `POST /chat`。
- [电商后端健康检查](http://127.0.0.1:18081/actuator/health) 应返回 `UP`。
- [电商管理后台](http://127.0.0.1:18081/admin/) 由本项目 Compose 服务提供。

若 localhost 受代理影响，可改用 127.0.0.1；`NO_PROXY` 用于让 Python 直接访问本机服务。

## 调试时观察什么

在调试后台选择已加载真实订单上下文的用户。先问「我的物流到哪了」，应出现 `clarification`，且本轮 `tool_calls` 为空。再明确提供属于当前用户的真实订单号，观察 `tool_calls[0].observation` 的摘要、关键事实、省略字段和 `next_action`。

对照 `session_state.tool_calling.raw_payload_keys` 与 `observation`，理解内部结果和回答依据的区别。省略列表中出现 `trackingNo` 不代表返回了运单号的值。再看 `session_state.model_answer.used_model`，确认最终措辞是否来自真实模型。

查询商品价格与库存时观察商品 Observation；询问通用活动规则时观察 `citations`。本版没有完整错误分类、重试、Hooks、MCP、Memory、Trace、HITL 或 Eval 平台，相关面板未启用属于课程能力边界。

## 代码结构

```text
code/
├── main.py
├── api/                  # HTTP 接口、请求响应和工具结果结构
├── agents/               # Lesson20Agent 编排
├── config/               # 配置读取
├── tools/                # 规划、澄清、运行时上下文和工具执行
├── integrations/         # 电商 HTTP 客户端
├── observability/        # ToolResult → Observation
├── models/               # 工具事实回答与稳定知识回答
├── embeddings/           # Embedding 客户端
├── rag/                  # 稳定知识检索、引用和缓存
├── agent_capabilities.json
├── knowledge_chunks.json
├── course_runtime/       # 独立项目保留的共享日志模块
└── requirements.txt      # 独立项目依赖
```

后端业务模块与第 20 课目录一致；`course_runtime/` 和 `requirements.txt` 保留在 `code/`，使独立项目可以安装和运行。项目根目录的 `ecommerce-backend/` 与 `docker-compose.infra.yml` 继续提供业务服务。本项目仅维护这一份项目 README，不添加逐课 README。
