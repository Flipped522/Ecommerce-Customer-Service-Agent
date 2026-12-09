# 电商客服 Agent

当前为第 21 版：在真实电商业务事实读取链路上增加错误分类、只读工具超时重试、模板兜底与高风险写操作前置拦截，并通过 `risk_level`、`needs_human_approval` 和 `degraded` 公开处理边界。订单、物流和商品事实来自电商后端或当前用户运行时上下文；稳定规则继续走 Hybrid RAG 与 citations。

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

### 第 21 版 · 错误分类与降级

实时业务接口和模型服务可能出现超时、查无记录、越权访问或服务不可用，用户也可能直接提出退款、取消与补偿等写操作诉求。当前版本引入 8 类 `ErrorCategory` 与 `RiskLevel`：高风险写操作在进入工具规划前直接阻断并给出转人工口径；只读工具遇到 `timeout` 时最多自动重试一次，仍失败则进入模板降级；模型回答异常时回退到模板口径并保留工具已核验的 `Observation` 摘要。

本版按照第 21 课机制拆解代码实现，重点把错误分类、受控重试、兜底话术和高风险边界摊开观察。实时工具链路由 `degradation/fallbacks.py` 组织确定性回复与演示级故障注入（消息包含「模型抽风」时触发 `ModelServiceError`），移除了第 20 版的 `models/answer_client.py`；稳定知识问题仍通过 `models/llm_client.py` 请求真实聊天模型。

## 核心代码

### 数据结构与错误分类契约

`code/api/schemas.py` 定义 `RiskLevel`、8 类 `ErrorCategory`（`timeout`、`validation_error`、`not_found`、`forbidden`、`business_error`、`model_unavailable`、`system_error`、`high_risk_write_blocked` 以及无错误时的 `none`）和 `DegradationState`，并扩展 `NextAction` 支持 `transfer_to_human`。`ToolSpec` 增加 `read_only` 与 `risk_level`；`ToolResult`、`Observation` 与 `ToolCallRecord` 记录 `error_category` 和总尝试次数 `attempts`；`ChatResponse` 顶层公开 `risk_level`、`needs_human_approval` 与 `degraded`。同文件声明 `ToolExecutionError` 与 `ModelServiceError`，把底层异常收敛为可分类的状态。

### 工具契约、风险分级与运行时上下文

`code/tools/contracts.py` 通过 `TOOL_SPECS` 声明 `get_order_logistics`、`get_product_inventory` 和 `get_refund_status` 三个工具的参数说明、`read_only=True` 与风险等级（前两者为 `low`，退款进度查询为 `medium`），供执行层判断重试策略并写入调试状态。

`code/tools/planning.py` 在 `classify_intent()` 中区分高风险 `refund_request`（「直接退款」「给我退钱」等）与只读 `refund_status_query`，再由 `classify_risk()` 判定风险等级：退款请求或包含「赔偿」「补偿」「直接退」的消息标记为 `high`，退款进度查询为 `medium`，其余为 `low`。缺少订单号时仍由 `pre_tool_clarification()` 生成追问，`plan_tool_action()` 组装只读工具动作。

`code/tools/runtime_context.py` 整理当前用户订单上下文与澄清候选，新增 `order_user_id()` 兼容提取订单所属用户 ID；`public_runtime_context()` 仅输出关联单号和订单数量等公开摘要。课程流程假设请求中的用户身份和订单上下文已由可信业务端校验；直接调用调试接口时，不能将客户端自报身份视为完整生产认证。

### 异常归类与只读工具受控重试

`code/integrations/ecommerce_client.py` 的 `ecommerce_get()` 不再吞掉 HTTP 异常，而是将 `httpx.TimeoutException` 转为 `timeout`，HTTP `404` 转为 `not_found`，`403` 转为 `forbidden`，其余状态码或连接错误转为 `model_unavailable` 并抛出 `ToolExecutionError`。客户端对本机地址关闭环境变量代理解析（`trust_env=not local_backend`），默认访问 `http://127.0.0.1:18081`。

`code/tools/tool_runtime.py` 将业务读取拆为 `read_business_tool()`（未查到订单或商品抛 `not_found`，非当前登录用户订单抛 `forbidden`），再由 `execute_tool_action()` 按工具契约控制重试：仅当 `spec.read_only` 为真且捕获到 `timeout` 时自动重试一次（`max_attempts = 2`），非超时错误或非只读操作立即停止，最终返回携带 `attempts` 与 `error_category` 的 `ToolResult`。

```python
max_attempts = 2 if spec.read_only else 1
for _ in range(max_attempts):
    attempts += 1
    try:
        return ToolResult(
            tool_name=action.tool_name,
            status="success",
            raw_payload=read_business_tool(action, request),
            attempts=attempts,
        )
    except ToolExecutionError as error:
        last_error = error
        if error.category != "timeout" or not spec.read_only:
            break
```

### Observation 与降级兜底策略

`code/observability/observation.py` 的 `build_observation()` 在工具成功时提取物流最新节点（`latest_logistics_event()`）、退款进度或商品库存价格摘要，并记录 `omitted_fields`；在工具失败时透传 `tool_result.error_category`，将 `timeout` 与 `model_unavailable` 的 `next_action` 设为 `fallback_answer`，其余错误设为 `answer_user`。`omitted_fields` 只是省略记录，实际筛选通过重新构造 `summary` 与 `facts` 完成。

`code/degradation/fallbacks.py` 集中维护 8 类错误的 `fallback_answer()` 保守模板话术，确保超时、无权限、未找到或高风险拦截时不编造业务事实。`compose_model_answer()` 负责基于 `Observation` 组织回复，并保留课程演示用的故障注入开关（用户输入含「模型抽风」时抛出 `ModelServiceError`）；真实生产系统中该异常应由模型客户端请求异常或健康状态检查触发。

### Agent 编排与接口入口

`code/agents/customer_service_agent.py` 的 `Lesson21Agent.chat()` 先分流稳定知识问题与实时业务问题。实时分支先调用 `classify_risk()`：若风险为 `high`，不进入工具规划与执行，直接记录 `high_risk_write_blocked` 并返回 `next_action="transfer_to_human"`、`needs_human_approval=True`、`degraded=True`。非高风险请求依次经过缺参澄清、工具执行与 Observation 构建：遇到工具 `timeout` 时记录 `retry_count = attempts - 1` 并返回超时兜底话术；捕获 `ModelServiceError` 时记录 `model_unavailable`，将模板兜底话术与工具已核验的 `observation.summary` 组合返回。`_session_state()` 统一输出 `tool_specs`、`observation` 与 `degradation`。

`code/main.py` 创建 FastAPI 应用和 `Lesson21Agent`；`code/api/routes.py` 提供 `/health`、`/capabilities` 和 `/chat`；`code/config/settings.py` 从项目根目录 `course.env` 或 `AGENT_COURSE_ENV` 指定位置读取配置；`code/agent_capabilities.json` 开启 `degradation`、`risk_level` 与 `needs_human_approval`。

```text
POST /chat
  → 稳定知识：Hybrid RAG → citations → 模型回答（degraded=False）
  → 实时业务：识别意图 → classify_risk()
      → 高风险（refund_request / 赔偿补偿）：阻断写操作 → transfer_to_human
      → 中低风险：缺订单号则 clarification；参数齐全则执行只读工具（timeout 可重试 1 次）
          → 工具 timeout：模板降级（fallback_answer）
          → 模型异常（ModelServiceError）：模板话术 + Observation 摘要
          → 正常返回：基于 Observation 输出回复
  → ChatResponse(risk_level, needs_human_approval, degraded, session_state)
```

### 沿用的知识检索与日志

`code/rag/planning.py` 生成检索计划，`knowledge_base.py` 加载 `knowledge_chunks.json`，`index_cache.py` 管理索引与缓存，`hybrid_retrieval.py` 合并向量和关键词召回，`prompting.py` 构建引用及模型消息。`code/embeddings/client.py` 请求 Embedding，`code/models/llm_client.py` 生成稳定知识回答。RAG 证据通过 `citations` 表达，不伪装成工具 Observation，也不制造工具超时或高风险降级事件。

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
- [Agent 健康检查](http://localhost:8000/health) 应返回 `{"status":"ok","lesson":"21"}`。
- [Agent API 文档](http://localhost:8000/docs) 可调用 `POST /chat`。
- [电商后端健康检查](http://127.0.0.1:18081/actuator/health) 应返回 `UP`。
- [电商管理后台](http://127.0.0.1:18081/admin/) 由本项目 Compose 服务提供。

若 localhost 受代理影响，可改用 127.0.0.1；`NO_PROXY` 用于让 Python 直接访问本机服务。

## 调试时观察什么

在调试后台选择已加载真实订单上下文的用户：

- **高风险写操作拦截**：发送「`SO20260602103000009-a1000009 直接退款，马上给我退钱`」或补偿诉求，应不产生 `tool_calls`，顶层返回 `risk_level="high"`、`needs_human_approval=true`、`next_action="transfer_to_human"`、`degraded=true`，且 `session_state.degradation.error_category` 为 `high_risk_write_blocked`。
- **只读工具查询与模型降级**：用当前用户的真实订单号查询物流或退款进度，正常时 `tool_calls[0].attempts` 为 `1`、`degraded=false`。在消息中加入「模型抽风」触发课程故障注入时，`error_category` 变为 `model_unavailable`、`next_action="fallback_answer"`，且回复在模板话术之后保留工具已核验的 `observation.summary`。若业务接口发生超时，只读工具会自动重试一次（`attempts=2`、`retry_count=1`）后回退到 `timeout` 兜底话术。
- **澄清、商品与稳定规则**：不带订单号问「我的物流到哪了」仍返回 `clarification`；查商品价格与库存观察商品 `Observation`；询问通用活动规则观察 `citations` 且 `degraded=false`。本版只标记 `needs_human_approval` 和转人工口径，尚未接入售后 Workflow、HITL 审批流、Hooks、MCP、Memory、Trace 或 Eval 平台，相关面板未启用属于课程能力边界。

## 代码结构

```text
code/
├── main.py
├── api/                  # HTTP 接口、请求响应、错误分类与降级状态结构
├── agents/               # Lesson21Agent 编排
├── config/               # 配置读取
├── tools/                # 工具契约、风险分级、澄清、运行时上下文与受控重试执行
├── integrations/         # 电商 HTTP 客户端与接口异常归类
├── observability/        # ToolResult → Observation 压缩与错误透传
├── degradation/          # 8 类错误兜底模板与模型故障降级
├── models/               # 稳定知识聊天模型客户端
├── embeddings/           # Embedding 客户端
├── rag/                  # 稳定知识检索、引用和缓存
├── agent_capabilities.json
├── knowledge_chunks.json
├── course_runtime/       # 独立项目保留的共享日志模块
└── requirements.txt      # 独立项目依赖
```

后端业务模块与第 21 课目录一致；`course_runtime/` 和 `requirements.txt` 保留在 `code/`，使独立项目可以安装和运行。项目根目录的 `ecommerce-backend/` 与 `docker-compose.infra.yml` 继续提供业务服务。本项目仅维护这一份项目 README，不添加逐课 README。
