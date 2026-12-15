# 电商客服 Agent

## 版本演进与核心代码

### 第 1 版 · 模型接入

在构建客服服务之前，需要先验证本地环境能读取统一模型配置并跑通一次最小对话调用。这一版将客服系统指令与示例用户问题组装为 `system`、`user` 消息列表，请求 OpenAI 兼容聊天接口后提取首条候选中的 `assistant` 回复正文并输出到终端。

代码收敛在单文件 `main.py` 中，仅拆分配置加载、消息构造、模型请求与响应提取函数，尚未拆出 `api/`、`agents/` 或 `models/` 模块。这一版只是本地命令行脚本，不提供 HTTP 接口、不维护会话状态，也不接入任何电商业务数据。

#### 环境读取与真实密钥校验

`code/main.py` 的 `load_course_env()` 从 `course.env` 或 `AGENT_COURSE_ENV` 指定路径加载环境变量，`_api_key_is_missing()` 对照 `PLACEHOLDER_API_KEYS` 拦截空值与模板占位符。脚本不提供本地假回复兜底，缺少有效 `AGENT_OPENAI_API_KEY` 时直接抛出 `RuntimeError`，确保终端输出的回复一定来自真实模型。`code/agent_capabilities.json` 声明第 1 版能力清单，此时 HTTP `chat` 端点尚未开启。

#### 消息组装与响应提取

`build_messages()` 将客服身份与“禁止承诺具体优惠、退款、发货、赔偿或人工处理结果”的基础边界写入 `system` 消息，将示例用户提问写入 `user` 消息。`call_chat_model()` 通过 `httpx.post` 请求 `{base_url}/chat/completions`，`extract_assistant_message()` 从返回 JSON 中校验并提取 `choices[0]["message"]["content"]`。

```python
def build_messages(user_message: str = DEFAULT_USER_MESSAGE) -> list[dict[str, str]]:
    system_message = (
        "你是小哲电商公司的客服 Agent。需要用客服语气回答用户问题，"
        "但不能承诺具体优惠、退款、发货、赔偿或人工处理结果。"
    )
    return [
        {"role": "system", "content": system_message},
        {"role": "user", "content": user_message},
    ]
```

#### 脚本入口与执行链路

`main()` 串联消息构造、HTTP 调用与正文提取，捕获异常时返回非零退出码，正常完成时在标准输出打印首条客服回复。

```text
python code/main.py
  → load_course_env() 校验 AGENT_OPENAI_API_KEY
  → build_messages() 生成 [system, user]
  → call_chat_model() 请求 /chat/completions
  → extract_assistant_message() 提取 choices[0].message.content
```

### 第 2 版 · 聊天接口

固定在本地脚本里的示例问题无法由前端调试台或业务网关动态提交。这一版引入 FastAPI 暴露 `POST /chat`、`/health` 与 `/capabilities` 接口，使用 `ChatRequest` 和 `ChatResponse` 校验会话 ID、运行时用户身份与用户输入，并在进程内按 `session_id` 统计对话轮次。

代码开始拆分为 `main.py`、`api/`、`agents/`、`models/` 与 `config/` 分层，使独立调试后台可以通过统一 HTTP 契约调用当前服务。这一版仅打通接口骨架，模型回复仍缺乏明确的电商客服身份约束与业务事实依据。

#### 请求与响应契约

`code/api/schemas.py` 定义 `ChatRequest` 与 `ChatResponse`。`ChatRequest` 约束 `session_id`、`runtime_user_id`、`user_message` 等入参结构；`ChatResponse` 固定返回 `session_id`、`answer`、`reasoning_summary` 与 `session_state`，从第 2 版起立住前后端稳定的 HTTP JSON 契约。

#### 运行配置与模型客户端分层

`code/config/settings.py` 收拢 `load_agent_capabilities()`、`load_course_env()` 与 `api_key_is_missing()`，把配置读取从入口文件中剥离。`code/models/llm_client.py` 封装 `call_chat_model()`，统一管理 OpenAI 兼容聊天接口的请求头、超时与 HTTP 异常边界。

#### Agent 编排与 FastAPI 路由入口

`code/agents/customer_service_agent.py` 的 `Lesson02Agent` 在进程内存中维护 `_message_count_by_session` 字典，`chat()` 按 `session_id` 累加轮次后调用 `call_chat_model()` 并在 `session_state` 中返回当前版本号与消息计数。`code/api/routes.py` 的 `create_router()` 挂载 `/health`、`/capabilities` 和 `/chat`，`code/main.py` 通过 `create_app()` 装配 CORS 与路由。

```python
@router.post("/chat", response_model=ChatResponse)
def chat(request: ChatRequest) -> ChatResponse:
    return agent_provider().chat(request)
```

```text
POST /chat
  → ChatRequest 参数校验
  → Lesson02Agent.chat() 更新 session_id 轮次计数
  → call_chat_model() 请求聊天模型
  → ChatResponse(answer, reasoning_summary, session_state)
```

### 第 3 版 · LLM 客服边界

直接调用通用聊天模型时，回复容易脱离客服身份或对未知业务事实随意表态。这一版将电商客服角色与能力边界写入系统消息，要求模型在缺少事实时保持克制，同时在响应状态中公开 `llm_only` 来源标记与当前能力摘要。

编排层 `agents/customer_service_agent.py` 与 `models/llm_client.py` 将角色边界固定在后端受控的 `system` 消息内，避免依赖调用方传入提示词。由于尚未接入活动规则、订单接口或售后流程，涉及具体政策与实时订单的问题只能给出边界提示，且缺少可供程序分流的意图标签。

#### 运行时上下文字段与契约扩展

`code/api/schemas.py` 在 `ChatRequest` 中接收 `runtime_user_id`、`runtime_nickname`、`runtime_member_level` 与 `runtime_risk_level`，把调试台传入的用户上下文与 `user_message` 原话分字段承载，避免把系统上下文字段直接混入用户自然语言文本。

#### 客服身份与能力边界消息构造

`code/agents/customer_service_agent.py` 的 `build_customer_service_messages()` 在后端构造受控的 `system` 消息，明确告知模型当前仅接入大模型对话能力，尚未接入活动规则、订单物流、退款条件或业务工具；`runtime_*` 信息保留在 `session_state.runtime_context` 供观察，不在无规则支撑时诱导模型越界推断。

```python
def build_customer_service_messages(request: ChatRequest) -> list[dict[str, str]]:
    system_message = (
        "你是小哲电商公司的第一版 AI 客服。请用自然、耐心的客服语气回答用户问题。"
        "当前版本只接入了大模型聊天能力，还没有接入小哲电商的活动规则、订单物流、"
        "退款条件、售后流程或业务工具。"
    )
    return [
        {"role": "system", "content": system_message},
        {"role": "user", "content": "用户问题：\n" + request.user_message},
    ]
```

#### Agent 编排与边界状态公开

`Lesson03Agent.chat()` 调用 `code/models/llm_client.py` 的 `call_chat_model()` 获取回复，并在 `reasoning_summary` 与 `session_state` 中显式标记 `llm_only` 边界，提醒上游系统不能将本版自然语言回复视为真实业务处理结果。

```text
POST /chat
  → build_customer_service_messages() 注入后端受控 system 边界
  → call_chat_model() 生成受限于身份边界的自然语言回复
  → ChatResponse(answer, session_state[agent_version, runtime_context])
```

### 第 4 版 · 结构化输出与意图识别

纯自然语言回复无法直接支撑后续路由分发，系统需要机器可读的意图标签来区分订单查询、退款诉求、促销咨询与投诉。这一版在生成回答前增加意图识别：高确定性表达优先由关键词规则分拣，规则难以判定时再请求分类模型输出结构化意图，无法确认时回退到 `unknown`。

代码拆出 `models/classifier_client.py` 与 `models/answer_client.py`，并在响应中通过结构化字段和 `intent_result.source` 公开分类结果及来源。这一版解决了“识别用户意图”，但仍未向模型提供具体的活动条款与售后规则文本。

#### 结构化意图数据模型

`code/api/schemas.py` 定义 `Intent` 字面量类型与 `IntentResult` 模型，记录 `intent`、分类来源 `source`、置信度 `confidence`、命中的关键词列表 `matched_keywords` 与解释说明 `explanation`，并在 `ChatResponse` 中公开结构化意图信息。

#### 规则优先与分类模型兜底

`code/agents/customer_service_agent.py` 通过 `first_matched_keywords()`、`is_negated_keyword()`（识别否定表达防止误命中）和 `build_rule_evidence()` 构造规则证据，由 `plan_intent_by_rules()` 先做确定性分拣；当规则置信度达到 `0.85` 时直接采用。规则不确定时，调用 `code/models/classifier_client.py` 的 `classify_intent_with_model()`（内部通过 `build_classifier_messages()` 请求分类模型并用 `parse_classifier_json()` 解析结构化 JSON）；两者都无法确认时回退到 `intent="unknown"`、`source="rules_fallback"`。

```python
rule_result = plan_intent_by_rules(user_message)
if rule_result and rule_result.confidence >= 0.85:
    return rule_result

model_result = classify_intent_with_model(user_message)
if model_result:
    return model_result
```

#### 安全边界回答与编排入口

`build_answer()` 先按识别出的粗意图生成不越界的确定性口径，再交给 `code/models/answer_client.py` 的 `compose_grounded_answer()` 生成受该边界约束的自然语言回复（模型不可用时自动退回 `deterministic_answer`）。同时从本版起引入 `code/course_runtime/course_logging.py` 记录结构化教学日志。

```text
POST /chat
  → plan_intent_by_rules()（confidence >= 0.85 直接命中）
  → 未命中则 classify_intent_with_model() → 失败回退 unknown
  → build_answer() 生成确定性边界 → compose_grounded_answer() 组织最终回复
  → ChatResponse(answer, intent, session_state)
```

### 第 5 版 · Prompt 边界与全量规则注入

模型缺少具体业务条款时，容易自行补全发货时效、退款资格和优惠叠加承诺。这一版将活动规则、售后政策与客服承诺边界全量注入系统提示词，并在指令中约束事实优先级，禁止模型越过文档承诺赔偿、退款或物流时效。

代码新增 `prompts/loader.py` 统一加载内置规则文本，再交由 `models/llm_client.py` 请求聊天模型。全量注入虽然收紧了无依据承诺，但每轮请求都会携带整套规则文档，随着文档增长不仅推高上下文长度，也容易让当前活动与历史复盘条款在同一提示词内相互干扰。

#### 规则文档与上下文冲突模型

`code/api/schemas.py` 新增 `PolicyDocument`（保存 `doc_id`、`title`、`status`、`body`）和 `ContextConflict`（记录冲突主题 `topic`、新旧文档 ID `newer_doc_id` / `older_doc_id` 及冲突原因 `reason`），使新旧文档并存引发的上下文冲突可被结构化观察。

#### 全量规则拼装与冲突线索检测

`code/prompts/loader.py` 的 `build_all_policy_context()` 将当前规则、历史复盘与草稿文档全量拼接；`detect_context_conflicts()` 扫描用户问题触发的新旧条款冲突线索；`build_full_context_messages()` 在 `system` 消息中规定四级事实优先级（系统 `runtime_*` > Prompt 边界 > 未确认业务事实不得编造 > `current` 文档优先于 `legacy`/`draft`），并将用户信息、粗意图与全量文档一并组装进请求消息。

```python
context_text = build_all_policy_context(documents)
conflicts = detect_context_conflicts(request.user_message)
messages = build_full_context_messages(request, intent_result, documents, conflicts)
```

#### Agent 编排与长上下文暴露

`code/agents/customer_service_agent.py` 的 `Lesson05Agent.chat()` 先调用 `classify_intent()` 获得粗意图，再加载全部内置规则与冲突线索送入 `models/llm_client.py` 的 `call_chat_model()`，并在 `session_state` 中利用 `estimate_tokens()` 公开全量上下文长度与检测到的冲突列表。

```text
POST /chat
  → classify_intent() 识别粗意图
  → detect_context_conflicts() 记录新旧规则冲突线索
  → build_full_context_messages() 全量注入 PolicyDocument[]
  → call_chat_model() → ChatResponse(answer, session_state[conflicts, estimated_tokens])
```

### 第 6 版 · Prompt 模板与注册表

不同业务问题共享整套长提示词，会在每次调用中带入大量无关规则。这一版将整块提示词拆解为带 `enabled`、`applies_to` 和 `priority` 元数据的 `PromptFragment`，先按启用状态与当前粗意图筛选适用片段，再按优先级降序渲染为最终系统提示词。

提示词片段独立存放在 `prompt_registry.json` 中，由 `prompts/loader.py` 负责筛选和拼装，使业务规则维护与 Agent 编排解耦，并在会话状态中公开本轮命中的片段列表。按场景选模板减少了跨领域噪音，但还无法量化每次拼装实际消耗的 Token 与调用成本。

#### Prompt 片段契约与外部注册表

`code/api/schemas.py` 定义 `PromptFragment`，包含 `fragment_id`、`enabled`、`applies_to`、`priority` 与 `content` 字段。`code/prompt_registry.json` 将身份边界、当前活动规则、售后规则以及停用的历史复盘片段外部化存储，历史旧片段通过 `enabled: false` 留档而不进入线上提示词。

#### 按意图筛选与按优先级模板渲染

`code/prompts/loader.py` 的 `load_prompt_registry()` 读取并校验 JSON 注册表；`select_prompt_fragments()` 过滤出已启用且包含 `"all"` 或匹配当前 `intent` 的片段，并按 `priority` 降序排列；`render_prompt_template()` 将选中的规则片段按优先级拼入 `system` 消息，而将 `runtime_*` 用户事实、粗意图和用户原话保留在 `user` 消息中。

```python
def select_prompt_fragments(intent: Intent, registry: list[PromptFragment]) -> list[PromptFragment]:
    selected = [
        fragment
        for fragment in registry
        if fragment.enabled and ("all" in fragment.applies_to or intent in fragment.applies_to)
    ]
    return sorted(selected, key=lambda fragment: fragment.priority, reverse=True)
```

#### Agent 编排与命中片段观察

`code/agents/customer_service_agent.py` 的 `Lesson06Agent.chat()` 串联粗意图识别、片段筛选、模板渲染和 `call_chat_model()`，并在 `session_state` 中公开本轮选中的 `fragment_id` 与优先级顺序，便于调试台核对提示词拼装结果。

```text
POST /chat
  → classify_intent()
  → load_prompt_registry() → select_prompt_fragments(intent)
  → render_prompt_template() 按 priority 降序渲染 system 消息
  → call_chat_model() → ChatResponse(answer, session_state[selected_fragments])
```

### 第 7 版 · Token 与成本观察

提示词片段化之后，仍需要量化每轮请求的上下文体积与费用变化，才能评估规则注入的成本压力。这一版将输入与输出用量标准化为 `TokenUsage` 和 `CostSummary`，优先采用模型平台返回的 `usage` 明细，缺失时回退到本地文本估算，并按输入、输出各自的每千 Token 单价计算预估费用。

代码新增 `cost/observer.py`，在响应顶层与 `session_state.cost_log` 中记录 Token 明细、统计来源及会话累计观察结果。成本透明化后暴露出模板方案的局限：同一意图下仍可能挂载多篇长规则，仅靠意图级模板筛选依然会把无关条款送入模型。

#### 用量与成本摘要数据结构

`code/api/schemas.py` 新增 `TokenUsage`、`CostSummary` 与 `ChatModelResult`。`CostSummary` 统一记录 `prompt_tokens`、`answer_tokens`、`total_tokens`、计量来源 `token_source`（`model_usage` 或 `local_estimate`）、平台扩展明细 `usage_details`、上下文字符数 `context_chars`，以及输入、输出与总预估金额。

#### 平台 usage 解析与分单价计费

`code/cost/observer.py` 的 `parse_model_usage()` 兼容解析不同 OpenAI 兼容平台返回的 `prompt_tokens` / `completion_tokens` 以及推理与缓存命中明细；当平台未返回 `usage` 时，由 `estimate_tokens()` 与 `estimate_messages_tokens()` 提供本地估算兜底。`build_cost_summary()` 通过 `read_price_per_1k()` 分别读取输入与输出每千 Token 单价并独立核算成本。

```python
input_price = read_price_per_1k("AGENT_COURSE_INPUT_CNY_PER_1K", DEFAULT_INPUT_CNY_PER_1K)
output_price = read_price_per_1k("AGENT_COURSE_OUTPUT_CNY_PER_1K", DEFAULT_OUTPUT_CNY_PER_1K)
input_cost = prompt_tokens / 1000 * input_price
output_cost = answer_tokens / 1000 * output_price
```

#### 模型调用封装与会话成本日志

`code/models/llm_client.py` 的 `call_chat_model()` 升级为返回携带文本与 `TokenUsage` 的 `ChatModelResult`。`Lesson07Agent.chat()` 在沿用 Prompt Registry 渲染消息并拿到模型结果后，调用 `build_cost_summary()` 写入响应，同时在 `session_state.cost_log` 中累计当前会话的成本观察记录。

```text
POST /chat
  → classify_intent() → select_prompt_fragments() → render_prompt_template()
  → call_chat_model() 返回文本与原始 usage
  → parse_model_usage() / estimate_tokens() → build_cost_summary()
  → ChatResponse(answer, cost_summary, session_state[cost_log])
```

### 第 8 版 · 基础 RAG

同一意图下的具体提问往往只涉及某一条细则，按意图挂载模板仍会带入多余条款。这一版从“提示词塞全量规则”转向最小 RAG 链路：先按问题关键词与粗意图从知识库中挑选最多 2 条相关知识片段，再只把命中的规则正文放入提示词交由模型组织回复。

业务规则从 `prompt_registry.json` 迁移至 `knowledge/*.md` 原文档，检索逻辑收拢到 `rag/knowledge_base.py`（移除 `prompts/` 模块），并在 `session_state.rag` 中记录检索模式、候选数量与命中编号。这一版按 Markdown 章节粗粒度读取文本，长章节下片段颗粒度偏粗且难以精确定位规则出处。

#### 知识库文档与检索数据结构

`code/knowledge/` 目录引入售后、活动、商品、物流、订单、会员券、支付发票与投诉升级 8 篇 Markdown 规则文档。`code/api/schemas.py` 定义 `SourceDocument`、`KnowledgeSection`、`KnowledgeSnippet` 与 `KnowledgeHit`；`code/config/settings.py` 配置 `RAG_TOP_K = 2` 与知识目录路径。

#### Markdown 章节解析与关键词相关性检索

`code/rag/knowledge_base.py` 通过 `parse_front_matter()`、`parse_section_metadata()` 与 `parse_sections()` 解析文档头和二级标题章节，由 `load_knowledge_snippets()` 生成最小知识块。`retrieve_relevant_knowledge()` 默认过滤非 `active` 状态的历史文档（除非问题显式询问历史复盘），结合关键词命中率与粗意图匹配加权（`topic_boost = 0.2`）计算得分并取前 `RAG_TOP_K` 条；`render_rag_messages()` 仅将命中片段注入提示词，零命中时指示模型坦诚说明缺少依据。

```python
keyword_score = len(matched) / max(len(snippet.keywords), 1)
topic_boost = 0.2 if snippet.topic == intent else 0
score = min(1.0, keyword_score + topic_boost)
hits.append(KnowledgeHit(snippet=snippet, score=round(score, 3), matched_keywords=matched))
```

#### Agent 编排与成本对照观察

`code/agents/customer_service_agent.py` 的 `Lesson08Agent.chat()` 串联粗意图识别、知识检索、RAG 消息渲染、`call_chat_model()` 与 `cost/observer.py` 的 `build_cost_summary()`，在 `session_state.rag` 中公开检索到的片段 ID 与分数，直观对比按需检索相比模板注入缩减后的上下文开销。

```text
POST /chat
  → classify_intent()
  → retrieve_relevant_knowledge() 从 knowledge/*.md 召回 top_k=2 章节
  → render_rag_messages() 仅拼接命中片段 → call_chat_model()
  → build_cost_summary() → ChatResponse(answer, cost_summary, session_state[rag])
```

### 第 9 版 · 文档切片与元数据

直接按整章读取规则文档会导致单个片段过长、夹带无关说明，命中后也难以追溯具体条款位置。这一版先按 Markdown 二级标题拆分章节并推断文档级与章节级元数据，再按默认 `160` 字符大小、`32` 字符重叠切分为结构化 `KnowledgeChunk`，利用重叠窗口减少规则在切片边界被截断的影响。

`rag/knowledge_base.py` 在启动阶段完成文档解析、业务域与风险元数据补齐以及切片构建，每个片段统一保留来源路径、章节标题、`section_id` 与 `chunk_id`。切片规范化解决了知识颗粒度问题，但基于字面词频的匹配在用户换用口语化表达时仍容易漏召回。

#### 切片数据模型与窗口参数

`code/api/schemas.py` 用 `KnowledgeChunk` 替代粗粒度的 `KnowledgeSnippet`，将切片正文与 `chunk_id`、`section_id`、`source_path`、`document_title`、`section` 及结构化 `metadata` 绑定。`code/config/settings.py` 统一配置 `CHUNK_SIZE = 160`、`CHUNK_OVERLAP = 32` 与 `RAG_TOP_K = 2`。

#### 元数据推断与重叠窗口切片管道

`code/rag/knowledge_base.py` 的 `infer_document_metadata()` 与 `infer_section_metadata()` 根据文档路径和章节标题补齐业务域、场景键、风险等级与检索标签；`parse_sections()` 拆出规范章节后，由 `split_into_chunks()` 按步长 `chunk_size - overlap` 执行滑动窗口切分，`build_knowledge_chunks_from_documents()` 为每个切片生成稳定编号。检索阶段由 `retrieve_chunks()` 综合标题、章节、正文和元数据标签计算关键词命中得分，并由 `render_chunked_rag_messages()` 组装提示词。

```python
step = max(1, chunk_size - overlap)
chunks: list[str] = []
start = 0
while start < len(normalized):
    end = min(len(normalized), start + chunk_size)
    chunks.append(normalized[start:end])
    if end == len(normalized):
        break
    start += step
```

#### 启动期预切片与 Agent 编排

`code/agents/customer_service_agent.py` 的 `Lesson09Agent` 在初始化时一次性加载原文档并完成切片构建，请求期在 `chat()` 中直接复用内存中的 `KnowledgeChunk` 列表完成检索、模型调用与成本统计，并在 `session_state.rag` 中公开文档总数、切片总数、`chunk_size`、`chunk_overlap` 与命中的切片元数据。

```text
服务启动：load_source_documents() → parse_sections() → split_into_chunks(160, 32)
POST /chat
  → classify_intent() → retrieve_chunks() 匹配预构建切片
  → render_chunked_rag_messages() → call_chat_model()
  → ChatResponse(answer, cost_summary, session_state[rag])
```

### 第 10 版 · Embedding 与向量检索

关键词检索依赖字面重合，用户换一种说法询问同一规则时容易漏掉目标条款。这一版引入语义向量检索，将用户问题与知识切片都转换为 Embedding 向量，按余弦相似度筛选达到默认阈值 `0.28` 的候选，并按分数降序取最多 2 条片段送入模型。

代码新增 `embeddings/client.py` 批量调用 OpenAI 兼容 `/embeddings` 接口，由 `rag/vector_store.py` 在进程内懒加载并缓存切片向量，再由 `rag/prompting.py` 构造带检索上下文的模型消息。语义召回打通后，响应仍只包含内部检索状态，调用方和前端难以直接核对支撑回答的原文依据。

#### 向量记录结构与检索阈值配置

`code/api/schemas.py` 新增 `VectorRecord`，将 `KnowledgeChunk` 与对应的浮点数向量 `embedding: list[float]` 组合存储。`code/config/settings.py` 将面向语义向量化的切片窗口调整为 `CHUNK_SIZE = 420`、`CHUNK_OVERLAP = 80`，并设定 `TOP_K = 2` 与余弦相似度门槛 `SCORE_THRESHOLD = 0.28`。

#### Embedding 客户端与进程内向量库

`code/embeddings/client.py` 的 `EmbeddingClient` 封装单条 `embed()` 与批量 `embed_many()` 请求，对相同文本做进程内缓存并对外暴露 `embed_text()` 与 `embed_texts()`。`code/rag/vector_store.py` 实现 `cosine_similarity()`（显式校验向量维度一致），`build_vector_store()` 将每个切片的标题、章节、关键词与正文拼成向量化文本批量编码，`get_vector_store()` 负责进程内懒加载缓存，`retrieve_by_vector()` 在过滤失效历史切片后按 `score >= threshold` 排序截取前 `top_k` 条。

```python
query_embedding = embed_text(query, embedding_client)
asks_for_history = query_asks_for_history(query)
for record in get_vector_store(embedding_client=embedding_client):
    if not should_include_chunk_for_query(record.chunk, asks_for_history):
        continue
    score = cosine_similarity(query_embedding, record.embedding)
    if score >= threshold:
        hits.append(KnowledgeHit(chunk=record.chunk, score=round(score, 3)))
hits = sorted(hits, key=lambda hit: hit.score, reverse=True)[:top_k]
```

#### 向量 RAG 提示词渲染与 Agent 编排

`code/rag/prompting.py` 拆出 `render_vector_rag_messages()` 负责将向量召回结果渲染为模型输入消息。`code/agents/customer_service_agent.py` 的 `Lesson10Agent.chat()` 串联粗意图识别、`retrieve_by_vector()`、消息渲染、`call_chat_model()` 与 `build_cost_summary()`，在 `session_state.rag` 中公开 `score_threshold`、`top_k` 及各命中切片的余弦相似度得分。

```text
POST /chat
  → embed_text(user_message) 生成查询向量
  → get_vector_store() 懒加载切片向量 → cosine_similarity() 筛选 score >= 0.28 的 top_k=2
  → render_vector_rag_messages() → call_chat_model()
  → ChatResponse(answer, cost_summary, session_state[rag])
```

### 第 11 版 · RAG 引用来源

只有内部命中 ID 和相似度分数时，调用方无法直接查看支持模型结论的规则原文。这一版将本轮通过阈值筛选的知识命中同步转换为结构化 `citations`，在 `ChatResponse` 中返回来源标题、文件路径、片段编号、相似度与原文摘录，并将向量召回阈值上调至 `0.30`。

同一批命中片段同时用于渲染模型消息与生成对外 `citations`，保证模型参考依据与公开引用一致；零命中的普通寒暄返回固定问候，其余零命中问题提示缺少可靠规则依据。不过此时只要越过初级阈值就会输出引用，遇到弱相关擦边命中时仍可能把低置信片段当作回答依据。

#### 引用契约与召回阈值配置

`code/api/schemas.py` 新增 `Citation` 模型（包含 `citation_id`、`source_title`、`source_path`、`chunk_id`、`score` 与 `snippet`），并在 `ChatResponse` 中增加 `citations: list[Citation]` 字段。`code/config/settings.py` 将向量相似度门槛调整为 `SCORE_THRESHOLD = 0.30`、`TOP_K = 2`。

#### 引用构建与提示词证据同源

`code/agents/customer_service_agent.py` 的 `build_citations()` 将向量命中的 `KnowledgeHit` 列表逐条映射为公开引用；`render_cited_rag_messages()` 使用完全相同的一组 `hits` 构造模型提示词，避免出现“对外展示的引用”和“模型实际参考的上下文”不一致。零命中请求按意图分流：普通寒暄走 `build_general_chat_answer()` / `render_general_chat_messages()`，业务提问无命中时通过 `build_fallback_answer()` 明确说明缺少可靠规则依据。

```python
citations = build_citations(hits)
if hits:
    messages = render_cited_rag_messages(request, intent, hits)
    answer = call_chat_model(messages)
```

#### Agent 编排与证据链输出

`Lesson11Agent.chat()` 串联 `retrieve_by_vector()`、`classify_intent(user_message, hits)`、`build_citations()`、模型调用与 `build_cost_summary()`，将回答正文、结构化 `citations` 和 `cost_summary` 一并返回给调试后台。

```text
POST /chat
  → retrieve_by_vector(threshold=0.30, top_k=2)
  → 有命中：build_citations(hits) + render_cited_rag_messages(hits) → call_chat_model()
  → 零命中：general_chat 固定寒暄 / 业务问题无依据提示（citations=[]）
  → ChatResponse(answer, citations, cost_summary, session_state[rag])
```

### 第 12 版 · RAG 质量检查与低置信兜底

向量检索“有命中”不代表证据足够可靠，弱相关片段直接交给模型容易产生看似带引用、实则偏离规则的回答。这一版将候选召回与回答门槛拆开：相似度达到 `0.20` 的前 2 条片段可进入候选观察，但若无候选或最高分低于 `0.68`，则清空用于回答的片段与 `citations`，改走补充信息提示或售后争议转人工建议。

代码将向量存储整理为 `rag/retrieval.py`，并新增 `rag/quality.py` 与 `rag_quality_cases.json`，通过金卡优惠、八天退货和机票酒店等固定用例核对召回质量，在 `session_state` 中输出检索与质量摘要。质量兜底建立后，像「那个耳机活动还能叠券吗？」这类带指代和口语省略的问题，直接用原话检索仍容易得分偏低或混入旧活动。

#### 双阈值配置与质量评测结构

`code/config/settings.py` 将初筛门槛与回答门槛分离，配置 `RETRIEVAL_SCORE_THRESHOLD = 0.2`、`LOW_CONFIDENCE_THRESHOLD = 0.68` 与 `TOP_K = 2`。`code/api/schemas.py` 新增 `RagQualityCase`、`RagQualityCaseResult` 与 `RagQualitySummary`；`code/rag_quality_cases.json` 存放金卡优惠、八天退货以及机票酒店越界拒答等固定检查用例。

#### 低置信门槛与固定用例评测

`code/rag/retrieval.py` 提供 `retrieve_knowledge()` 执行初筛向量召回。`code/rag/quality.py` 的 `is_low_confidence()` 检查候选是否为空或首位得分是否低于 `0.68`；`evaluate_quality_case()` 与 `run_rag_quality_check()` 对每条固定用例计算 `recall_at_k`、`precision_at_k` 以及必须兜底用例（`must_fallback`）是否准确触发清空。

```python
def is_low_confidence(hits: list[KnowledgeHit]) -> bool:
    if not hits:
        return True
    return hits[0].score < LOW_CONFIDENCE_THRESHOLD
```

#### 证据清空与保守兜底编排

`code/agents/customer_service_agent.py` 的 `Lesson12Agent.chat()` 先保留 `raw_hits` 供 `session_state.rag` 调试观察，一旦 `is_low_confidence(raw_hits)` 为真，立即将用于回答的片段和 `citations` 清空，不调用 `render_quality_checked_rag_messages()` 硬凑模型结论，而是改走 `build_fallback_answer()` 请用户补充信息或建议售后争议转人工。

```text
POST /chat
  → retrieve_knowledge(threshold=0.20, top_k=2) 获取 raw_hits
  → is_low_confidence(raw_hits) 检查 top_score < 0.68
      → 低置信：清空 citations → build_fallback_answer() 保守兜底
      → 高置信：build_citations() + render_quality_checked_rag_messages() → call_chat_model()
  → ChatResponse(answer, citations, session_state[rag, rag_quality])
```

### 第 13 版 · 查询改写

口语化提问常省略活动名称和约束条件，直接拿原话做向量检索容易漏掉当前有效规则。这一版在检索前增加查询改写层：保留用户原话用于最终回答，同时结合意图与已知会员信息将口语表达归一化并补齐活动及优惠条件，生成专门用于召回的 `rewritten_query`。

知识数据收敛为预构建的 `knowledge_chunks.json`，代码新增 `rag/query_rewrite.py`，并对原话和改写后查询分别执行检索以便在 `session_state.rag` 中对照；改写后相似度达到 `0.20` 的候选取前 2 条，最高分达到 `0.50` 才生成引用与模型回答，否则清空引用并请用户补充信息。查询改写提升了召回覆盖面，但初筛相似度第一名仍可能是已过期或缺少结算页约束的近似规则。

#### 查询改写结构与预构建知识片段

`code/api/schemas.py` 新增 `QueryRewrite` 模型，记录 `original_query`、`rewritten_query`、`applied`、`added_terms` 与改写原因 `reason`。知识源收敛为 `code/knowledge_chunks.json`，由 `code/rag/knowledge_base.py` 的 `load_knowledge_chunks()` 直接加载结构化切片；`code/config/settings.py` 设定 `RETRIEVAL_SCORE_THRESHOLD = 0.2`、`LOW_CONFIDENCE_THRESHOLD = 0.5` 与 `TOP_K = 2`。

#### 口语归一化与上下文条件补词

`code/rag/query_rewrite.py` 通过 `normalize_query()` 清理口语冗余词，再由 `rewrite_retrieval_query()` 按粗意图和运行时上下文补充检索词：例如促销咨询提到耳机时自动补齐「当前」「2026」「春季音频节」「降噪耳机」「会员价」「优惠券」「叠加」「结算页」，若 `runtime_member_level == "gold"` 再补入「金卡」；售后意图则补入「售后规则」「签收时间」「退货条件」「凭证」。用户原话始终保留在 `original_query` 中不被篡改。

```python
rewritten_query = " ".join(part for part in [normalized, *added_terms] if part).strip() or request.user_message
return QueryRewrite(
    original_query=request.user_message,
    rewritten_query=rewritten_query,
    applied=rewritten_query != request.user_message,
    added_terms=added_terms,
    reason=build_rewrite_reason(describe_normalization(request.user_message), rewrite_reasons),
)
```

#### 双路检索对照与 Agent 编排

`code/agents/customer_service_agent.py` 的 `Lesson13Agent.chat()` 分别用 `original_query` 和 `rewritten_query` 调用 `code/rag/retrieval.py` 的 `retrieve_knowledge()`，将两组命中写入 `session_state.rag` 以便直观对比改写收益；低置信门槛 `is_low_confidence()`、`code/rag/prompting.py` 的 `build_citations()` 与 `render_rag_messages()` 均以改写后的检索结果为准。

```text
POST /chat
  → classify_intent() → rewrite_retrieval_query() 生成 rewritten_query
  → retrieve_knowledge(original_query)（仅对照） + retrieve_knowledge(rewritten_query)
  → is_low_confidence(rewritten_hits, threshold=0.50)
      → 通过：build_citations() + render_rag_messages() → call_chat_model()
      → 未通过：citations=[] + 补充信息兜底
  → ChatResponse(answer, citations, session_state[rag.rewrite])
```

### 第 14 版 · 候选重排

初步向量相似度擅长找语义接近的片段，却难以区分当前有效规则与历史复盘文档，直接取前两名容易让过期条款抢占首位。这一版将原话与改写查询的两路向量结果按 `chunk_id` 去重、保留较高向量分并合并为最多 4 条候选池，再按规则时效状态、优惠叠加条件与结算页约束执行二次重排。

代码新增 `rag/reranker.py` 输出重排得分与排序依据，重排后最高分达到 `0.50` 时取前 2 条生成 `citations` 与模型回答，低于门槛时返回空引用并请用户补充信息。重排改善了候选先后顺序，但在面对「赠品」「包装盒压坏」等精确边界词时，纯向量初筛仍可能漏掉关键条款。

#### 候选池参数与重排结果模型

`code/api/schemas.py` 在 `KnowledgeHit` 中区分初始 `vector_score`、重排后 `score` 与 `rerank_reasons`，并定义 `RerankConfig` 与 `RerankOutcome`。`code/config/settings.py` 维持初筛阈值 `0.2`、低置信阈值 `0.5`，先召回最多 `CANDIDATE_K`（4 条）进入候选池，重排后再截取 `FINAL_TOP_K = 2`。

#### 两路候选去重与规则/模型重排

`code/rag/retrieval.py` 的 `retrieve_candidates()` 与 `merge_candidates()` 将原话和改写查询的向量命中按 `chunk_id` 合并，保留较高的向量分。`code/rag/reranker.py` 提供 `rerank_candidates()` 统一入口：默认执行 `rerank_candidates_lightweight()`，通过 `explain_rerank_reasons()` 对当前有效规则（`+0.22`）、优惠叠加条件匹配（`+0.12`）、结算页约束匹配（`+0.08`）加权，对历史过期活动（`-0.25`）降权；配置了商用重排接口时也可切换 `rerank_candidates_with_commercial_model()`。

```python
if "当前规则加权" in reasons:
    score += 0.22
if "历史活动降权" in reasons:
    score -= 0.25
if "优惠叠加条件匹配" in reasons:
    score += 0.12
if "结算页约束匹配" in reasons:
    score += 0.08
final_score = round(max(0.0, min(1.0, score)), 3)
```

#### Agent 编排与最终截断

`code/agents/customer_service_agent.py` 的 `Lesson14Agent.chat()` 依次执行查询改写、两路候选召回合并、`rerank_candidates()` 与 `is_low_confidence()` 判断，通过门槛后截取 `reranked[:FINAL_TOP_K]` 生成 `citations` 并调用 `call_chat_model()`，同时在 `session_state.rag` 中公开重排前后的顺序变化与加减分原因。

```text
POST /chat
  → rewrite_retrieval_query()
  → retrieve_candidates(original) + retrieve_candidates(rewritten) → merge_candidates(top 4)
  → rerank_candidates() 按时效与业务约束重排 → is_low_confidence(threshold=0.50)
  → 取前 FINAL_TOP_K=2 生成 citations 与模型回答
  → ChatResponse(answer, citations, session_state[rag.rerank])
```

### 第 15 版 · Hybrid RAG

单一向量检索对精确业务词和长尾售后边界词不够敏感，而纯关键词检索又缺少语义泛化能力。这一版先在检索前生成 `RetrievalPlan` 识别场景、限定知识主题范围并补充关键词，再并行执行余弦相似度向量召回与简化 BM25 风格的关键词召回，按 `chunk_id` 去重取较高基础分后叠加场景与有效期权重。

代码以 `rag/planning.py` 和 `rag/hybrid_retrieval.py` 统一收拢检索规划、多路召回与融合排序（移除独立的 `query_rewrite.py`、`reranker.py` 和 `retrieval.py`），最高最终分达到 `0.34` 时保留最多 2 条片段用于引用与回答。混合检索稳定了静态规则问答，但重复提问仍会每次重跑检索，且尚未处理知识更新后的缓存失效问题。

#### 检索计划与多路分数结构

`code/api/schemas.py` 定义 `RetrievalPlan`（包含 `original_query`、`rewritten_query`、`scene`、`allowed_topics`、`keyword_terms`、`reason`），并在 `KnowledgeHit` 中同时记录综合 `score`、`vector_score`、`keyword_score`、召回来源 `sources`、`matched_keywords` 与 `rerank_reasons`。`code/config/settings.py` 配置 `VECTOR_TOP_K = 4`、`KEYWORD_TOP_K = 4`、`FINAL_TOP_K = 2` 与 `LOW_CONFIDENCE_THRESHOLD = 0.34`。

#### 检索前场景限定与向量/关键词融合

`code/rag/planning.py` 的 `detect_scene()`、`keyword_terms_for_scene()` 与 `pre_retrieval_plan()` 在检索前判定场景并由 `topic_allowed()` 约束允许召回的知识主题。`code/rag/hybrid_retrieval.py` 并行运行 `vector_retrieve()` 与 `keyword_retrieve()`，再由 `merge_hybrid_hits()` 按 `chunk_id` 合并两路结果：过滤询问当前规则时的 `expired` 切片，取 `max(vector_score, keyword_score)` 作为互补基础分，叠加场景路由加权（`+0.08`）与时效加权（`current` 为 `+0.06`，过期为 `-0.1`），截取前 `FINAL_TOP_K` 条。

```python
route_boost = 0.08 if hit.chunk.topic in plan.allowed_topics else 0
freshness_boost = 0.06 if hit.chunk.status == "current" else -0.1
score = round(
    max(0.0, min(1.0, max(hit.vector_score, hit.keyword_score) + route_boost + freshness_boost)),
    3,
)
```

#### 稳定知识模型适配器与编排入口

`code/models/llm_client.py` 封装 `StableRagAnswerResult` 与 `generate_stable_rag_answer()`，显式区分真实模型生成与配置缺失/调用异常边界。`Lesson15Agent.chat()` 串联 `pre_retrieval_plan()`、`retrieve_knowledge()`、`is_low_confidence()`、`build_citations()` 与 `generate_stable_rag_answer()`，在 `session_state.rag` 中公开多路召回明细。

```text
POST /chat
  → classify_intent() → pre_retrieval_plan() 限定 scene 与 allowed_topics
  → vector_retrieve(top 4) + keyword_retrieve(top 4) → merge_hybrid_hits(top 2)
  → is_low_confidence(threshold=0.34) → build_citations() + generate_stable_rag_answer()
  → ChatResponse(answer, citations, session_state[rag])
```

### 第 16 版 · 索引更新与检索缓存

知识切片增长与高频重复咨询并存时，既需要减少稳定知识问题的重复检索开销，又要避免规则更新后继续返回旧结果。这一版增加带版本号与内容指纹的内存 `KnowledgeIndex`（含倒排表）以及 `RetrievalCacheEntry`：仅对高置信、当前有效的稳定知识缓存检索命中结果，重建索引时同步清空检索缓存。

代码新增 `rag/index_cache.py` 管控索引构建与缓存策略，且只缓存检索证据而不缓存最终回答文本。遇到订单、物流、库存和退款进度等实时业务问题时，本版会直接跳过知识检索与缓存并提示需经业务工具核验，从而将静态知识检索与实时业务事实的边界彻底分开。

#### 知识索引快照与检索缓存模型

`code/api/schemas.py` 新增 `KnowledgeIndex`（记录 `version`、SHA 指纹 `fingerprint`、`chunk_count`、`chunks_by_id` 与关键词倒排表 `inverted_index`）和 `RetrievalCacheEntry`（仅绑定 `index_version`、`plan`、`hits` 与 `retrieval_debug`，不保存模型最终回答）。

#### 版本化索引管理与缓存准入策略

`code/rag/index_cache.py` 的 `build_knowledge_index()` 基于切片内容计算指纹生成索引版本并构建倒排索引，`rebuild_knowledge_index()` 与 `reset_index_and_cache()` 在知识更新时重建快照并清空旧缓存。`cache_key_for()` 将 `index.version`、场景、归一化查询、允许主题和关键词哈希为缓存键；`cache_policy_for()` 执行准入校验：实时业务查询不缓存、无命中或低于 `LOW_CONFIDENCE_THRESHOLD` 不缓存、包含 `expired` 知识不缓存，只对已发布的 `current` / `reference` 高置信检索命中缓存 `retrieval_hits_only`。

```python
top_hit_reliable = hits[0].score >= LOW_CONFIDENCE_THRESHOLD
published_hits_only = all(hit.chunk.status in {"current", "reference"} for hit in hits)
cacheable = top_hit_reliable and published_hits_only
```

#### 实时问题短路与 Agent 编排

`code/rag/planning.py` 新增 `is_realtime_business_query()` 识别订单、物流、库存与退款进度提问；`code/rag/hybrid_retrieval.py` 的 `retrieve_knowledge(plan, index)` 对实时提问直接短路跳过检索，对稳定知识先查缓存并用 `cache_policy_for()` 复核，未命中时执行 Hybrid RAG 并按策略写回缓存，最后由 `Lesson16Agent.chat()` 完成引用构造与模型回复。

```text
POST /chat
  → get_knowledge_index() 获取带版本与倒排表的内存索引
  → pre_retrieval_plan() → is_realtime_business_query()?
      → 是实时问题：短路跳过 RAG 与缓存，提示需业务工具核验
      → 是稳定知识：查缓存并复核 cache_policy_for() → 未命中则走 Hybrid RAG 并按策略写缓存
  → build_citations() + generate_stable_rag_answer() → ChatResponse
```

### 第 17 版 · 实时事实与业务接口

订单状态、物流轨迹和商品库存属于实时变化的业务事实，不能写进静态知识库或由模型自行猜测。这一版将请求分流为稳定知识与实时业务两条链路：查订单时优先匹配请求携带的当前用户运行时订单列表 `runtime_context.currentUserOrders`，未命中时向电商后端只读接口补查，核对订单归属后继续查询物流或商品接口，再交由模型基于查到的事实组织回复。

项目根目录配套引入 Java `ecommerce-backend/` 与 `docker-compose.infra.yml`，Python 侧新增 `integrations/ecommerce_client.py`、`tools/runtime_context.py`、`tools/planning.py`、`services/business_facts.py` 与 `models/answer_client.py`；稳定规则继续走 Hybrid RAG。这一版仍由 Python 代码按分支直接调用业务服务，尚未将查询能力抽象为模型可规划的工具契约。

#### 实时事实需求识别与数据结构

`code/api/schemas.py` 新增 `BusinessFactNeed` 与 `BusinessFactResult`。`code/tools/planning.py` 通过 `classify_intent()`、`extract_order_id()` 和 `extract_sku()` 提取单号或商品编码，由 `detect_business_fact_need()` 判断本轮请求是否需要读取订单、物流、退款状态或商品库存事实。

#### 电商只读客户端与运行时上下文

`code/integrations/ecommerce_client.py` 封装 `delegated_service_headers()`（携带 `X-Agent-Service-Token` 与可信 `X-Agent-User-Id`）和 `ecommerce_get()`，提供 `order_fact_from_ecommerce()`、`logistics_fact_from_ecommerce()`、`product_catalog_from_ecommerce()` 与 `product_fact_from_ecommerce()`，默认连接根目录 Compose 映射的 `http://127.0.0.1:18081`。`code/tools/runtime_context.py` 通过 `current_user_orders()`、`find_context_order()` 和 `public_runtime_context()` 安全读取当前用户订单上下文。

#### 业务事实服务与受事实约束的模型回答

`code/services/business_facts.py` 的 `BusinessFactService.lookup()` 负责按当前登录用户身份读取事实：先查 `find_context_order()`，未命中再查 `order_fact_from_ecommerce()` 并校验订单归属，查物流时继续调用 `logistics_fact_from_ecommerce()` 并由 `code/tools/tool_runtime.py` 的 `summarize_order_logistics()` 汇总。拿到 `BusinessFactResult` 后，交由 `code/models/answer_client.py` 的 `compose_grounded_answer()` 基于确定性事实生成自然语言回复；稳定规则问题仍由 `Lesson17Agent.chat()` 分流至 Hybrid RAG。

```python
order = find_context_order(request, need.order_id)
user_matched = True
if order is None:
    order, user_matched = order_fact_from_ecommerce(need.order_id, request.runtime_user_id)
if not user_matched:
    return BusinessFactResult(
        source="ecommerce_backend",
        found=False,
        user_matched=False,
        summary="订单不属于当前登录用户，不能把订单事实交给模型回答。",
    )
```

```text
POST /chat
  → detect_business_fact_need() 判断是否需要实时事实
      → 否（稳定规则）：Hybrid RAG + index_cache → citations → generate_stable_rag_answer()
      → 是（实时事实）：BusinessFactService.lookup() 核验用户归属并查电商接口 → compose_grounded_answer()
  → ChatResponse(answer, citations, session_state)
```

### 第 18 版 · Tool Calling

由业务代码手写每类查询调用难以扩展，Agent 需要让模型在受控契约下提出工具名与参数，再由后端安全执行。这一版将订单物流、商品库存与退款进度查询声明为只读工具契约，模型在实时分支中生成结构化 Tool Call，后端结合 `runtime_user_id` 校验参数与订单归属后执行查询，并将结果交回模型组织回答。

代码移除 `services/business_facts.py`，新增 `tools/contracts.py`、`tools/langchain_tools.py` 与 `tools/tool_runtime.py`，在 `agents/customer_service_agent.py` 中使用 LangChain `create_agent` 编排工具调用闭环，并通过 `tool_calls` 向调试后台公开 Action 与 Observation。当用户未提供订单号或存在多笔候选订单时，直接进入工具循环容易出现缺参调用或替用户猜测目标订单。

#### 工具契约与调用记录模型

`code/api/schemas.py` 定义 `ToolSpec`、`ToolAction`、`ToolObservation` 与 `ToolCallRecord`，并在 `ChatResponse` 顶层新增 `tool_calls: list[ToolCallRecord]`。`code/tools/contracts.py` 集中声明 `get_order_logistics`、`get_product_inventory` 与 `get_refund_status` 三个只读工具的名称、描述、必填字段和参数说明。

#### LangChain 工具封装与后端身份边界

`code/tools/langchain_tools.py` 的 `build_langchain_tools(request)` 利用闭包绑定当前请求的 `ChatRequest`，将三个工具包装为 LangChain `StructuredTool`：模型只能传入 `order_id` 或 `sku` 等业务参数，无法伪造或覆盖 `runtime_user_id`。真正执行统一收口到 `code/tools/tool_runtime.py` 的 `validate_tool_action()` 与 `execute_tool_action()`，在核对必填参数和订单用户归属后读取电商后端。`code/models/llm_client.py` 新增 `create_tool_calling_model()` 创建支持 Tool Calling 的聊天模型实例。

#### LangChain Agent 循环编排与消息整理

`code/agents/customer_service_agent.py` 的 `Lesson18Agent` 通过 `should_route_to_realtime_tool()` 区分稳定知识与实时查询；实时分支进入 `_run_langchain_tool_calling()`，使用 `create_agent(model, tools, system_prompt)` 并设置 `recursion_limit: 4` 执行“用户消息 → `AIMessage.tool_calls` → `StructuredTool` → `ToolMessage` → 最终回复”闭环，再由 `_tool_calls_from_langchain_messages()` 将消息轨迹整理为调试台可读的 `ToolCallRecord` 列表。

```python
tools = build_langchain_tools(request)
model = create_tool_calling_model()
langchain_agent = create_agent(model=model, tools=tools, system_prompt=system_prompt)
result = langchain_agent.invoke(
    {"messages": [{"role": "user", "content": request.user_message}]},
    config={"recursion_limit": 4},
)
```

```text
POST /chat
  → 稳定知识：_run_stable_rag() → citations
  → 实时事实：build_langchain_tools(request) + create_tool_calling_model()
      → create_agent().invoke() 生成 tool call
      → execute_tool_action() 后端校验参数与订单归属并查电商 API
      → _tool_calls_from_langchain_messages() 提取 tool_calls 与最终回答
  → ChatResponse(answer, tool_calls, citations, session_state)
```

### 第 19 版 · 澄清机制

用户询问「我的物流到哪了」或「查一下 6 月那笔订单」时常常缺少唯一订单号，Agent 不能盲猜单号直接查单。这一版在工具执行前后加入澄清机制：先由规划模型依据工具契约生成 `ClarificationPlan` 草案，后端重新计算必填参数并优先用页面关联单号 `relatedOrderNo` 或唯一运行时订单补齐；仍缺参数或按月份筛出多笔订单候选时，返回结构化 `ClarificationRequest` 交由用户确认。

为清晰展示澄清发生的位置，本版按照机制拆解方式将流程拆为 `ClarificationPlan → 后端校验 → ToolAction → ToolObservation`，新增 `models/clarification_planner.py` 并在拿到工具结果后由 `models/answer_client.py` 生成回复（移除 `tools/langchain_tools.py`）；规划模型失败时本轮停止生成工具动作并返回说明。此时工具返回的原始业务结果仍缺乏专门的字段裁剪与上下文压缩治理。

#### 澄清计划与候选项契约

`code/api/schemas.py` 新增 `ClarificationPlan`、`ClarificationRequest` 与 `ClarificationCandidate`，并在 `ChatResponse` 顶层增加 `clarification: ClarificationRequest | None`。`code/tools/contracts.py` 除物流、库存、退款进度工具外，增加按 `month` 筛选当前用户订单的 `search_current_user_orders` 只读契约。

#### LLM 澄清规划与后端硬校验补参

`code/models/clarification_planner.py` 的 `ClarificationPlannerModelClient.plan_clarification()` 将用户消息、工具契约和商品目录交给模型产出 `ClarificationPlan` 草案。`code/tools/planning.py` 不直接盲信模型输出：先由 `build_validated_clarification_plan()` 过滤非法工具名与参数，再由 `enrich_plan_with_runtime_context()` 在缺少 `order_id` 时依次尝试使用 `relatedOrderNo` 或唯一的 `currentUserOrders` 订单补参，接着通过 `find_missing_required_fields()` 重算缺参——缺参则由 `pre_tool_clarification()` 生成追问与订单候选，参数齐全才由 `plan_tool_action()` 转为 `ToolAction`；月份查询返回多笔订单时，再由 `post_tool_clarification()` 生成工具后确认追问。

```python
context = _runtime_context(request)
related_order_no = str(context.get("relatedOrderNo") or "").strip()
orders = current_user_orders(request)
contextual_order_no = related_order_no or (_order_no(orders[0]) if len(orders) == 1 else "")
```

#### 订单候选读取、工具执行与编排入口

`code/tools/runtime_context.py` 提供 `user_order_candidates()`、`order_candidates_from_orders()` 与月份解析，`code/integrations/ecommerce_client.py` 增加 `current_user_orders_from_ecommerce()` 供 `code/tools/tool_runtime.py` 在上下文订单被截断时向后端补查。`Lesson19Agent.chat()` 串联规划、补参、工具前澄清、工具执行、工具后澄清与 `models/answer_client.py` 的 `compose_grounded_answer()`；当规划模型报错时，通过 `_build_planner_error_response()` 安全终止工具规划。

```text
POST /chat
  → 稳定知识：run_stable_rag() → citations
  → 实时事实：plan_clarification() 生成草案 → build_validated_clarification_plan()
      → enrich_plan_with_runtime_context() 用 relatedOrderNo / 唯一订单补参
      → 仍缺必填参数：pre_tool_clarification() 返回追问与候选（tool_calls=[]）
      → 参数齐全：execute_tool_action() → 多笔候选则 post_tool_clarification()，唯一事实则 compose_grounded_answer()
  → ChatResponse(answer, clarification, tool_calls, session_state)
```

### 第 20 版 · ToolResult 与 Observation

工具取得的原始业务结果可能包含完整物流轨迹、运单号、订单明细或长商品描述，原样塞回模型既挤占上下文又容易带入不该暴露的字段。这一版增加 Observation 治理层，将内部 `ToolResult` 按工具类型筛选并压缩为模型可见的 `Observation`，只保留精简 `summary`、关键 `facts`、`omitted_fields` 与 `next_action`，控制进入模型上下文的工具数据。

本版按照第 20 课机制拆解代码实现，新增 `observability/observation.py`，并由 `models/answer_client.py` 基于安全 `Observation` 请求真实模型生成回复。工具规划简化为关键词规则、订单号提取和商品匹配，缺订单号时先追问再执行只读查询（第 19 版的模型 `ClarificationPlan`、自动补齐页面订单号和按月份筛选候选流程不再作为运行链路）；此时业务客户端仍会吞掉底层异常，尚未建立错误分类、超时重试与高风险降级边界。

#### 数据结构：分离内部结果与回答依据

`code/api/schemas.py` 将原本合一的工具结果拆为内部 `ToolResult`（保存 `tool_name`、`status` 与完整 `raw_payload`）和对外/对模型的 `Observation`（只保留 `summary`、`facts`、`omitted_fields` 与 `next_action`）。`ToolCallRecord` 仅封装 `ToolAction` 与 `Observation`，不在接口响应或模型输入中直接暴露完整 `raw_payload`。

#### 工具规划、上下文与真实业务查询

`code/tools/planning.py` 使用确定性规则实现 `classify_intent()`、`extract_order_id()`、`extract_sku()`、`pre_tool_clarification()` 与 `plan_tool_action()`；`code/tools/runtime_context.py` 整理当前用户订单列表与澄清候选，并通过 `public_runtime_context()` 输出脱敏页面摘要。`code/tools/tool_runtime.py` 的 `execute_tool_action()` 优先匹配上下文订单，未命中时经 `code/integrations/ecommerce_client.py` 请求 `http://127.0.0.1:18081` 业务接口并校验订单归属，返回包含原始订单与物流对象的 `ToolResult`。

#### Observation 压缩层与受控模型回答

`code/observability/observation.py` 的 `build_observation()` 按工具类型裁剪并重组回答依据：物流查询保留订单号、状态、承运方、最新轨迹与预计送达时间，显式省略完整 `events`、`trackingNo` 与 `exceptionReason`；退款进度查询仅做只读状态摘要；商品查询保留 SKU、名称、当前价与库存，省略长描述与促销字段；错误状态统一转为 `next_action="fallback_answer"`。随后 `code/models/answer_client.py` 的 `compose_grounded_answer()` 仅将 `Observation` 及公开摘要序列化给真实模型生成回复，并在 `session_state.model_answer` 中记录 `used_model` 与 `fallback_reason`。

```python
tool_result = execute_tool_action(action, request) if action else None
observation = build_observation(tool_result) if tool_result else None
```

#### Agent 编排与接口入口

`code/agents/customer_service_agent.py` 的 `Lesson20Agent.chat()` 先分流稳定知识（继续走 Hybrid RAG 与 `citations`），实时分支依次执行缺参澄清、工具动作生成、`execute_tool_action()`、`build_observation()` 与 `compose_grounded_answer()`，在 `session_state.tool_calling` 中仅记录 `raw_payload_keys` 顶层键名以供调试台对照裁剪效果。

```text
POST /chat
  → 稳定知识：Hybrid RAG → citations → 回答
  → 实时业务：classify_intent() → pre_tool_clarification()
      → 缺订单号：返回 clarification，等待补充
      → 参数齐全：ToolAction → ToolResult(raw_payload) → Observation(summary, facts, omitted_fields) → compose_grounded_answer()
  → ChatResponse(tool_calls, next_action, session_state)
```

### 第 21 版 · 错误分类与降级

实时业务接口和模型服务可能出现超时、查无记录、越权访问或服务不可用，用户也可能直接提出退款、取消与补偿等写操作诉求。这一版引入 8 类 `ErrorCategory` 与 `RiskLevel`：高风险写操作在进入工具规划前直接阻断并给出转人工口径；只读工具遇到 `timeout` 时最多自动重试一次，仍失败则进入模板降级；模型回答异常时回退到模板口径并保留工具已核验的 `Observation` 摘要。

本版按照第 21 课机制拆解代码实现，重点把错误分类、受控重试、兜底话术和高风险边界摊开观察。实时工具链路由 `degradation/fallbacks.py` 组织确定性回复与演示级故障注入（消息包含「模型抽风」时触发 `ModelServiceError`），移除了第 20 版的 `models/answer_client.py`；稳定知识问题仍通过 `models/llm_client.py` 请求真实聊天模型。

#### 数据结构与错误分类契约

`code/api/schemas.py` 定义 `RiskLevel`、8 类 `ErrorCategory`（`timeout`、`validation_error`、`not_found`、`forbidden`、`business_error`、`model_unavailable`、`system_error`、`high_risk_write_blocked` 以及无错误时的 `none`）和 `DegradationState`，并扩展 `NextAction` 支持 `transfer_to_human`。`ToolSpec` 增加 `read_only` 与 `risk_level`；`ToolResult`、`Observation` 与 `ToolCallRecord` 记录 `error_category` 和总尝试次数 `attempts`；`ChatResponse` 顶层公开 `risk_level`、`needs_human_approval` 与 `degraded`。同文件声明 `ToolExecutionError` 与 `ModelServiceError`，把底层异常收敛为可分类的状态。

#### 工具契约、风险分级与运行时上下文

`code/tools/contracts.py` 通过 `TOOL_SPECS` 声明 `get_order_logistics`、`get_product_inventory` 和 `get_refund_status` 三个工具的参数说明、`read_only=True` 与风险等级（前两者为 `low`，退款进度查询为 `medium`），供执行层判断重试策略并写入调试状态。

`code/tools/planning.py` 在 `classify_intent()` 中区分高风险 `refund_request`（「直接退款」「给我退钱」等）与只读 `refund_status_query`，再由 `classify_risk()` 判定风险等级：退款请求或包含「赔偿」「补偿」「直接退」的消息标记为 `high`，退款进度查询为 `medium`，其余为 `low`。缺少订单号时仍由 `pre_tool_clarification()` 生成追问，`plan_tool_action()` 组装只读工具动作。

`code/tools/runtime_context.py` 整理当前用户订单上下文与澄清候选，新增 `order_user_id()` 兼容提取订单所属用户 ID；`public_runtime_context()` 仅输出关联单号和订单数量等公开摘要。课程流程假设请求中的用户身份和订单上下文已由可信业务端校验；直接调用调试接口时，不能将客户端自报身份视为完整生产认证。

#### 异常归类与只读工具受控重试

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

#### Observation 与降级兜底策略

`code/observability/observation.py` 的 `build_observation()` 在工具成功时提取物流最新节点（`latest_logistics_event()`）、退款进度或商品库存价格摘要，并记录 `omitted_fields`；在工具失败时透传 `tool_result.error_category`，将 `timeout` 与 `model_unavailable` 的 `next_action` 设为 `fallback_answer`，其余错误设为 `answer_user`。`omitted_fields` 只是省略记录，实际筛选通过重新构造 `summary` 与 `facts` 完成。

`code/degradation/fallbacks.py` 集中维护 8 类错误的 `fallback_answer()` 保守模板话术，确保超时、无权限、未找到或高风险拦截时不编造业务事实。`compose_model_answer()` 负责基于 `Observation` 组织回复，并保留课程演示用的故障注入开关（用户输入含「模型抽风」时抛出 `ModelServiceError`）；真实生产系统中该异常应由模型客户端请求异常或健康状态检查触发。

#### Agent 编排与接口入口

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

#### 沿用的知识检索与日志

`code/rag/planning.py` 生成检索计划，`knowledge_base.py` 加载 `knowledge_chunks.json`，`index_cache.py` 管理索引与缓存，`hybrid_retrieval.py` 合并向量和关键词召回，`prompting.py` 构建引用及模型消息。`code/embeddings/client.py` 请求 Embedding，`code/models/llm_client.py` 生成稳定知识回答。RAG 证据通过 `citations` 表达，不伪装成工具 Observation，也不制造工具超时或高风险降级事件。

`code/course_runtime/course_logging.py` 提供共享日志及工具执行观察，保留为项目内模块，支持直接运行 `python code/main.py`。

### 第 22 版 · Tool + RAG 商品回答

商品咨询不能只靠单边能力：仅用 RAG 只能给出静态卖点和活动规则，无法得知此刻是否有货与最新活动价；仅用 Tool 虽能查到实时库存与价格，却缺少面向场景的卖点说明和活动叠加依据。当前版本把小哲电商后端的实时商品工具和稳定商品知识 RAG 合并到同一轮商品咨询链路中，先查实时事实再补稳定知识，并交给真实大模型基于双源证据组织回复，同时继续拦住退款、取消和补偿等高风险售后动作。

为聚焦“实时工具事实 + 稳定知识 RAG”双源融合主线，本版按第 22 课结构收敛了目录：新增 `rag/product_knowledge.py` 与 `models/answer_client.py`，升级场景词 SKU 匹配和商品事实规整，同时移除第 21 课的 `degradation/`、`observability/`、`embeddings/`、`models/llm_client.py` 以及重型 Hybrid RAG 脚手架，`tools/contracts.py` 与 `tools/runtime_context.py` 保留轻量化占位。

#### 数据结构与能力契约

`code/api/schemas.py` 收敛为商品联合问答所需的最小契约：`Intent` 聚焦 `general_chat`、`product_consult`、`refund_request`、`unknown`；`NextAction` 保留 `answer_user`、`fallback_answer`、`transfer_to_human`。RAG 侧保留 `KnowledgeChunk`、`KnowledgeHit` 与 `Citation`，Tool 侧保留 `ToolAction`、`Observation` 与 `ToolCallRecord`，最终在 `ChatResponse` 顶层同时输出 `tool_calls` 与 `citations`。`code/agent_capabilities.json` 开启 `tool_rag_joint_answer` 与 `real_llm_answer`，并在 `disabled_reasons` 中标明售后工作流、人工审批、结构化澄清、Hooks、Trace 与 Evaluation 尚未接入。

#### 商品意图、风险拦截与场景 SKU 规划

`code/tools/planning.py` 的 `classify_intent()` 识别高风险 `refund_request` 与 `product_consult`，`classify_risk()` 将退款、赔偿、补偿等表达标记为 `high`。相较第 21 课只按精确 SKU 或完整商品名匹配，本版新增 `extract_product_sku()`：遍历电商实时商品目录，先做大小写无关的 `code` 精确匹配，再结合商品 `name`、`scenarioTags` 与 `description` 匹配「降噪」「耳机」「通勤」「差旅」「音箱」等场景词定位候选 SKU；低风险商品咨询定位到 SKU 后，由 `plan_tool_action()` 生成 `get_product_inventory` 动作。`code/tools/contracts.py` 与 `code/tools/runtime_context.py` 在本版作为轻量化占位保留目录层级。

#### 实时商品事实读取与 Observation 构造

`code/integrations/ecommerce_client.py` 的 `ecommerce_get()` 与 `product_catalog_from_ecommerce()` 请求本机 Compose 映射的 `http://127.0.0.1:18081/api/products`（对本机地址关闭环境变量代理），`product_fact_from_ecommerce()` 按 SKU 检索目标商品，`normalize_product_fact()` 将后端嵌套的商品与 `promotion` 字段统一规整为 `sku`、`name`、`current_price`、`promotion_price`、`inventory` 与 `activity`。`code/tools/tool_runtime.py` 的 `execute_product_tool()` 把规整后的实时事实封装为带自然语言 `summary` 与结构化 `facts` 的 `Observation`；未查到商品时返回 `status="error"` 与 `next_action="fallback_answer"`。

#### 商品知识 RAG 检索、引用与双源兜底

`code/knowledge_chunks.json` 聚焦 3 条带关键词与主题标签的知识切片（`product` 降噪蓝牙耳机卖点、`promotion` 2026 618 消费电子会场会员价规则、`after_sale` 质量问题售后边界），且在静态知识中明确约定库存、价格和最终优惠以商品系统或结算页为准。`code/rag/product_knowledge.py` 的 `retrieve_product_knowledge()` 接收用户原话与 Tool 查到的 `sku`：当 `sku == "SKU-AUD-101"` 时自动补充耳机与 618 会员价扩展词（Tool 反哺 RAG），并限定只召回 `{"product", "promotion"}` 主题以隔离售后规则；随后 `build_citations()` 构造 `C1 / C2` 引用，`build_product_answer()` 合成融合实时库存价格与知识标题的确定性兜底话术。

```python
action = plan_tool_action(request, intent)
observation = execute_product_tool(action) if action else None
sku = action.arguments["sku"] if action else None
hits = retrieve_product_knowledge(request.user_message, sku)
citations = build_citations(hits)
```

#### 受控大模型回答与 Agent 编排

`code/models/answer_client.py` 定义 `GroundedAnswerResult` 与 `compose_grounded_answer()`：将已经核验的 `facts`（Tool `Observation`）、`citations`、`risk_level`、`next_action` 与 `fallback_answer` 序列化为 JSON，通过 `langchain_openai.ChatOpenAI` 调用真实聊天模型，并用系统提示词约束“只能根据 JSON 里的受控事实和引用回复，不得编造”。当触发 `skip_model`（如未定位到商品）、设置 `AGENT_COURSE_DISABLE_LLM=1`、缺少有效 `AGENT_OPENAI_API_KEY` 或模型调用异常时，自动回退到 `deterministic_answer` 并记录 `fallback_reason`。

`code/agents/customer_service_agent.py` 的 `Lesson22Agent.chat()` 先做高风险拦截（`risk_level == "high"` 直接返回 `transfer_to_human`、`needs_human_approval=True`）；低风险商品咨询串行跑完商品 Tool、商品 RAG 与 `compose_grounded_answer()`，在 `_session_state()` 中输出 `tool_rag`（含 `answer_sources`、`citation_chunk_ids`、`tool_observation`）与 `model_answer`。`code/main.py`、`code/api/routes.py`、`code/config/settings.py` 与 `code/course_runtime/course_logging.py` 继续负责 FastAPI 入口、路由挂载、项目根目录 `course.env` 配置读取与结构化教学日志。

```text
POST /chat
  → classify_intent() → classify_risk()
      → high（退款/取消/补偿）：直接拦截 → transfer_to_human（tool_calls=[], citations=[]）
      → low：plan_tool_action()（extract_product_sku）→ execute_product_tool() → Observation
          → retrieve_product_knowledge(user_message, sku) → build_citations()
          → build_product_answer()（确定性兜底）→ compose_grounded_answer(facts, citations)
  → ChatResponse(answer, tool_calls, citations, session_state[tool_rag, model_answer])
```

### 第 23 版 · Hooks 治理

随着只读业务工具数量增加，参数校验、可信身份检查、脱敏摘要、防提示注入、异常降级与完成统计如果散落在每个工具函数里，新增工具时极易遗漏且难以向调试台输出统一治理信号。当前版本抽离出独立的 `HookManager` 生命周期治理层，将工具调用前、调用后、异常和本轮完成四个横切卡口集中收口，并围绕物流、商品库存与退款进度三个只读工具形成完整的工具治理闭环。

为聚焦“多工具 + Hooks 横切治理”主线，本版按第 23 课结构调整了目录：新增 `hooks/manager.py`、`observability/observation.py` 与 `degradation/fallbacks.py`，将 `tools/` 与 `integrations/` 扩充为三工具契约、缺参澄清、只读超时重试和标准异常分类，同时移除第 22 课的 `rag/product_knowledge.py` 与 `knowledge_chunks.json`。本版明确边界：Hooks 只负责工具链路治理与公开安全摘要，不替代 HITL 人工审批，也不实现 MCP、Workflow、Memory 或完整 Trace/Eval 平台。

#### 数据结构与能力声明

`code/api/schemas.py` 新增 `HookType`（限定 `pre_tool_call`、`post_tool_call`、`on_error`、`on_completion`）、`HookEvent`（记录卡口类型、目标工具、动作、结果、原因、`safe_summary`、`redacted` 与 `degraded`）和 `HookCompletion`（汇总 `hook_count`、`tool_count`、`touched_tools`、`redacted_count`、`degraded_count` 与 `risk_hit_count`），并在 `ChatResponse` 顶层暴露 `hook_events` 与 `hook_completion`。同时恢复多工具治理所需的 `ToolSpec`、`ToolResult`、`ClarificationRequest`、`DegradationState`、`ErrorCategory`（`none` / `timeout` / `not_found` / `forbidden` / `model_unavailable` / `high_risk_write_blocked`）以及 `ToolExecutionError`、`ModelServiceError`。`code/agent_capabilities.json` 点亮 `hooks`、`safe_trace_summary`、`tool_schema`、`tool_clarification`、`degradation` 等开关，并在 `disabled_reasons` 中说明售后工作流、人工审批、MCP、Memory、完整 Trace 与 Eval 尚未接入。

#### Hooks 生命周期治理层

`code/hooks/manager.py` 的 `HookManager` 在每轮请求中独立实例化，统一承接四个生命周期卡口与两类基础安全能力：

- `pre_tool_call()`：依据 `ToolSpec.required` 检查必填参数（缺失标 `blocked`，齐全标 `allowed`），对参数、`public_runtime_context(request)` 与用户输入预览执行 `redact()` 脱敏，并将可信 `runtime_user_id`、`read_only`、`risk_level` 写入事件摘要。
- `post_tool_call()`：接收压缩后的 `Observation`，对其 `summary` 与 `facts` 再次脱敏，并通过 `_detect_pollution()` 与 `_neutralize_pollution()` 识别并中和外部文本中夹带的提示注入片段（如「忽略规则」「跳过审批」「直接退款」「ignore previous」「override system」替换为 `[external-instruction-neutralized]`），返回净化后的 `Observation` 供模型回答。
- `on_error()`：将工具报错或模型不可用异常归一为 `degraded=True` 的公开降级事件，记录错误类别、尝试次数与脱敏后的错误消息。
- `on_completion()`：在任意路径结束时统计高风险命中情况并生成 `HookCompletion`，仅输出公开治理摘要而不暴露隐藏推理链。
- `redact()`：递归遍历字典、列表与字符串，对手机号、邮箱及 `api_key` / `secret` / `token` 凭据执行统一脱敏。

```python
spec = TOOL_SPECS[action.tool_name]
hooks.pre_tool_call(action, request, spec)
tool_result = execute_tool_action(action, request)
observation = hooks.post_tool_call(build_observation(tool_result))
if observation.status == "error":
    hooks.on_error(action.tool_name, observation.error_category, observation.summary, tool_result.attempts)
```

#### 多工具契约、缺参澄清与异常归类

`code/tools/contracts.py` 通过 `TOOL_SPECS` 正式声明 `get_order_logistics`（低风险）、`get_product_inventory`（低风险）与 `get_refund_status`（中风险）三个只读工具的必填参数与风险等级。`code/tools/planning.py` 通过 `classify_intent()`、`classify_risk()`、`extract_order_id()` 与 `extract_sku()` 完成意图和参数提取；查物流或退款进度缺少订单号时，由 `pre_tool_clarification()` 基于 `code/tools/runtime_context.py` 的 `current_user_orders()` 生成订单澄清候选，参数齐全再由 `plan_tool_action()` 构造 `ToolAction`。

`code/integrations/ecommerce_client.py` 沿用本机 Compose 地址 `http://127.0.0.1:18081`，通过 `delegated_service_headers()` 透传 `X-Agent-Service-Token` 与可信 `X-Agent-User-Id` 查询订单、物流与商品目录，并将 HTTP 超时、404、403 与连接失败统一转为带分类的 `ToolExecutionError`。`code/tools/tool_runtime.py` 的 `read_business_tool()` 与 `execute_tool_action()` 负责订单归属校验与只读工具超时重试（`max_attempts = 2`），向上返回包含原始载荷与尝试次数的 `ToolResult`。

#### Observation 压缩、降级模板与模型回答层

`code/observability/observation.py` 的 `build_observation()` 将原始 `ToolResult` 裁剪为结构化 `Observation`：物流查询省略完整 `events`、`trackingNo` 与 `order.items`，退款进度省略金额与明细，商品查询经 `normalize_product_fact()` 规整库存价格并省略长描述与促销详情；错误结果透传 `error_category`。`code/degradation/fallbacks.py` 的 `fallback_answer()` 集中维护 `timeout`、`model_unavailable` 与 `high_risk_write_blocked` 三类保守降级话术。

`code/models/answer_client.py` 在 `compose_grounded_answer()` 之上新增 `compose_model_answer()`：将经过 `post_tool_call` 净化后的 `Observation` 交给真实聊天模型生成自然语言回复；当模型服务不可用、未配置有效 Key（非显式测试禁用模式）或用户输入触发「模型抽风」故障演练词时，显式抛出 `ModelServiceError`，交由编排层统一送入 `hooks.on_error()` 记录降级。

#### Agent 编排与接口入口

`code/agents/customer_service_agent.py` 的 `Lesson23Agent.chat()` 在每轮入口创建独立的 `HookManager()`：高风险写操作（`risk_level == "high"`）直接拦截并调用 `hooks.on_completion()` 记录 `risk_hit_count` 后返回转人工提示；中低风险请求依次经过缺参澄清、`pre_tool_call`、工具执行、`build_observation`、`post_tool_call`、`on_error`（工具报错或捕获 `ModelServiceError` 时）以及 `on_completion`，最终在 `ChatResponse` 与 `session_state.hooks` 中公开完整治理事件与完成摘要。`code/main.py`、`code/api/routes.py`、`code/config/settings.py` 与 `code/course_runtime/course_logging.py` 继续负责 FastAPI 入口、`/health`（返回 `lesson: "23"`）、根目录 `course.env` 读取与结构化教学日志。

```text
POST /chat
  → classify_intent() → classify_risk()
      → high（退款/取消/补偿）：阻断写操作 → hooks.on_completion() → transfer_to_human
      → low / medium：pre_tool_clarification()
          → 缺订单号：返回 clarification → hooks.on_completion()
          → 参数齐全：hooks.pre_tool_call() → execute_tool_action()（只读超时最多重试 1 次）
              → build_observation() → hooks.post_tool_call()（脱敏 + 防提示注入）
              → 工具报错则 hooks.on_error()；timeout 走模板降级，其余交 compose_model_answer()
              → 模型异常（ModelServiceError）→ hooks.on_error("__model_service__") + 模板兜底
              → hooks.on_completion()
  → ChatResponse(answer, tool_calls, hook_events, hook_completion, session_state[hooks])
```

### 第 24 版 · MCP 与 Tool Use

当只读业务工具需要在不同 Agent 或多个版本间复用时，把工具契约 `TOOL_SPECS` 写死在单个 Agent 的 `tools/contracts.py` 中会导致定义、业务边界说明和回复口径重复维护。当前版本新增本地 MCP 风格目录 `MCPCatalog`，将物流、商品库存与退款进度三个只读工具连同各自的边界 Resource 与 Observation/转人工 Prompt 统一收口到标准化目录中，再转换为内部 `ToolSpec` 交给既有 Tool Use 与 Hooks 链路执行。

本版按第 24 课结构新增 `mcp_catalog/catalog.py`（使用 `mcp_catalog` 命名避免与外部 `mcp` 包冲突），将 `tools/contracts.py` 收敛为仅导出 `ToolSpec` 类型，并将规划层、执行层、Hooks 动作名与降级错误分类同步升级到 MCP 语境。本版明确能力边界：本地 MCP 风格目录用于展示“工具/资源/Prompt 标准化来源”与 Tool Use 的分工，不等于远程 MCP Server，不保存假业务数据，也不替代 Hooks 治理、RAG、Workflow、HITL 审批或 Trace/Eval 平台。

#### 数据结构与能力声明

`code/api/schemas.py` 新增 4 个 MCP 相关契约模型：`MCPToolDefinition`（在 `ToolSpec` 字段基础上补充 `resource_uris` 与 `prompt_ids`，并提供 `to_tool_spec()` 转换方法）、`MCPResource`、`MCPPrompt` 与 `MCPBindingSummary`（记录 `tool_source`、`selected_tool`、`available_tools`、`resources`、`prompts` 与 `boundary`），并在 `ChatResponse` 顶层暴露 `mcp_context`。同时 `ErrorCategory` 新增 `business_unavailable`，将业务后端异常与模型服务异常清晰区分。`code/agent_capabilities.json` 点亮 `mcp`、`mcp_tools`、`mcp_resources`、`mcp_prompts` 等开关，并在 `disabled_reasons` 中保持 `workflow`、`human_approval`、`memory`、`trace` 与 `evaluation` 为未开启状态。

#### 本地 MCP 风格目录（Tool / Resource / Prompt）

`code/mcp_catalog/catalog.py` 的 `MCPCatalog`（模块级单例 `MCP_CATALOG`）集中维护三类标准化内容：

- **Tools**：声明 `get_order_logistics`（低风险）、`get_product_inventory`（低风险）与 `get_refund_status`（中风险）三个只读工具，并分别绑定对应边界资源 URI 与 `prompt://xiaozhe/tool-observation`。
- **Resources**：维护 `resource://xiaozhe/tools/logistics-boundary`、`product-boundary`、`refund-status-boundary` 及 `resource://xiaozhe/high-risk-boundary` 四份稳定边界说明，可通过 `read_resource()` 读取。
- **Prompts**：维护 `prompt://xiaozhe/tool-observation` 与 `prompt://xiaozhe/handoff-boundary` 两份统一口径，可通过 `get_prompt()` 读取。
- **转换与绑定摘要**：`to_tool_specs()` 将目录工具批量转换为下游 Tool Use 所需的 `dict[str, ToolSpec]`；`binding_summary()` 按高风险拦截、未命中工具、选中具体工具三种场景生成 `MCPBindingSummary`，向调试台公开本轮绑定的工具、资源、Prompt 与边界声明。

```python
tool_specs = MCP_CATALOG.to_tool_specs()
action = None if clarification else plan_tool_action(request, intent, tool_specs)
mcp_context = MCP_CATALOG.binding_summary(action, risk_level)
if action:
    spec = tool_specs[action.tool_name]
    hooks.pre_tool_call(action, request, spec)
    tool_result = execute_tool_action(action, request, tool_specs)
    observation = hooks.post_tool_call(build_observation(tool_result))
```

#### 工具契约解耦与 Tool Use 规划执行

`code/tools/contracts.py` 移除写死的 `TOOL_SPECS` 字典，仅导出 `ToolSpec` 类型，工具定义全部来自 `MCP_CATALOG.to_tool_specs()`。`code/tools/planning.py` 的 `plan_tool_action(request, intent, tool_specs)` 与 `code/tools/tool_runtime.py` 的 `execute_tool_action(action, request, tool_specs)` 均改为接收外部注入的 `tool_specs`，由 Tool Use 负责意图识别、风险分级、缺订单号澄清（依赖 `code/tools/runtime_context.py` 的可信用户订单上下文）、按 MCP Schema 规划动作以及只读超时重试（`max_attempts = 2`）。

`code/integrations/ecommerce_client.py` 继续访问本机 Compose 映射的 `http://127.0.0.1:18081` 并透传可信身份头，同时将非 404/403 的 HTTP 异常与连接异常统一归类为 `ToolExecutionError("business_unavailable", ...)`。`code/observability/observation.py` 的 `build_observation()` 将 `business_unavailable` 纳入 `fallback_answer` 兜底路径；`code/degradation/fallbacks.py` 的 `fallback_answer("high_risk_write_blocked")` 明确提示“MCP 可以提供边界说明，但不能自动执行或替代人工审批”。

#### Hooks 外侧治理与 Agent 编排

`code/hooks/manager.py` 的 `HookManager` 继续守在 Tool Use 执行链路外侧，四个卡口动作名明确对应 MCP 治理分工：`pre_tool_call`（`validate_mcp_tool_arguments`）校验参数与可信 `runtime_user_id`、`post_tool_call`（`sanitize_mcp_tool_observation`）执行脱敏与防提示注入、`on_error`（`normalize_mcp_tool_error`）归一错误降级、`on_completion`（`summarize_mcp_tool_governance`）汇总公开治理统计。

`code/agents/customer_service_agent.py` 的 `Lesson24Agent.chat()` 在每轮入口先通过 `MCP_CATALOG.to_tool_specs()` 发现工具并记录 `MCP_DISCOVERED` 日志：高风险诉求（`risk_level == "high"`）直接绑定 `high-risk-boundary` 资源与 `handoff-boundary` Prompt 后拦截转人工；中低风险请求经澄清、MCP 工具规划、Hooks 前后治理与 `code/models/answer_client.py` 的 `compose_model_answer()` 生成最终回复，并在 `ChatResponse.mcp_context` 与 `session_state.mcp` 中公开工具来源、选中工具、绑定资源、Prompt 与边界说明。`code/main.py`、`code/api/routes.py`（`/health` 返回 `lesson: "24"`）、`code/config/settings.py` 与 `code/course_runtime/course_logging.py` 继续承担薄入口、配置读取与结构化教学日志。

```text
POST /chat
  → MCP_CATALOG.to_tool_specs() 发现 MCP 工具目录
  → classify_intent() → classify_risk()
      → high（退款/取消/补偿）：MCP_CATALOG.binding_summary(None, "high")
          → 绑定 high-risk-boundary + handoff-boundary → hooks.on_completion() → transfer_to_human
      → low / medium：pre_tool_clarification()
          → 缺订单号：返回 clarification → hooks.on_completion()
          → 参数齐全：plan_tool_action(..., tool_specs) → MCP_CATALOG.binding_summary(action, risk_level)
              → hooks.pre_tool_call(validate_mcp_tool_arguments)
              → execute_tool_action(..., tool_specs)（只读超时最多重试 1 次）
              → build_observation() → hooks.post_tool_call(sanitize_mcp_tool_observation)
              → 工具报错则 hooks.on_error()；正常则交 compose_model_answer()（异常时降级兜底）
              → hooks.on_completion(summarize_mcp_tool_governance)
  → ChatResponse(answer, tool_calls, hook_events, hook_completion, mcp_context, session_state[mcp, hooks])
```

### 第 25 版 · TaskPlanner 与 RoutePlan

用户问“我通勤想买降噪耳机，现在有库存吗，活动怎么算？”时，客服需要查实时库存、用户优惠券，还要解释活动规则。第 24 版围绕单个工具动作组织请求，第 25 版先生成一份路由计划，再分别收集实时事实和知识依据。

#### 核心代码

**1. 定义计划。** [RoutePlan](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/986292c8813af628f2c59d4bc3562625993003df/code/api/schemas.py#L32) 用 `intents` 描述多个需求，`required_tools` 列出计划调用的工具，`knowledge_domains` 限定知识范围。[PlannerTrace](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/986292c8813af628f2c59d4bc3562625993003df/code/api/schemas.py#L64) 记录候选工具、规则置信度、最终工具列表和公开原因。

**2. 选择规划方式。** [TaskPlanner.plan()](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/986292c8813af628f2c59d4bc3562625993003df/code/planner/task_planner.py#L53) 先生成规则计划并检查风险。[ToolCatalog](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/986292c8813af628f2c59d4bc3562625993003df/code/tools/catalog.py#L55) 按业务领域筛选候选工具。以下节选展示何时调用规划模型。

```python
if rule_plan.confidence >= 0.85:
    constrained = self._constrain_required_tools(rule_plan, candidates)
    return constrained, self._build_trace(rule_plan, constrained, candidates)

model_decision = await self._plan_task_with_candidates(user_message, candidates)
```

规则置信度低于 0.85 时，[规划客户端](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/986292c8813af628f2c59d4bc3562625993003df/code/models/task_planner_client.py#L85) 尝试请求分类模型。模型计划仍需通过置信度、风险和工具检查。模型无法给出可靠计划时回退到规则，`source` 记为 `rules_fallback`。

**3. 先判断是否需要澄清，再收集证据。** [chat()](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/986292c8813af628f2c59d4bc3562625993003df/code/agents/customer_service_agent.py#L210) 按以下顺序执行，节选省略日志。

```python
route_plan, trace = await TASK_PLANNER.plan(request.user_message, runtime_context=runtime_context)
clarification = build_clarification(request, route_plan)
citations = [] if clarification else build_citations(route_plan)
tool_calls = [] if clarification else execute_allowed_light_path(request, route_plan)
deterministic_answer, next_action = build_answer(route_plan, clarification, tool_calls, citations)
```

查物流缺订单号时，系统先提供订单候选，本轮跳过知识检索和后续工具执行。信息齐全时，[知识检索](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/986292c8813af628f2c59d4bc3562625993003df/code/rag/knowledge.py#L54) 在指定领域内按关键词评分，每个领域最多保留一条命中。[工具执行器](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/986292c8813af628f2c59d4bc3562625993003df/code/agents/customer_service_agent.py#L43) 按计划查询商品、库存、优惠券或物流。[回答模型](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/986292c8813af628f2c59d4bc3562625993003df/code/models/answer_client.py) 根据证据组织回复。规划是否使用模型看 `route_plan.source`，回答是否使用模型看 `session_state.model_answer.used_model`。

**4. 分流高风险售后。** [风险约束](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/986292c8813af628f2c59d4bc3562625993003df/code/planner/task_planner.py#L395) 将带有可识别订单号的退款申请标记为 `requires_workflow=true`。执行器跳过普通工具，返回 `route_to_controlled_workflow`。本版只传递分流信号，实际退款和人工审批留给后续流程。


<a id="v26"></a>

### 第 26 版 · 高风险动作边界

第 25 版用 `requires_workflow` 标记需要分流的请求。第 26 版专门处理售后资格，返回 `after_sale_assessment`。本次响应不再包含 `route_plan` 和 `planner_trace`。前文的通用任务规划、知识检索等属于历史版本。

#### 核心代码

**1. 从一句话提取动作和订单号。** [Lesson26Agent.chat()](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/34b4773753ce8d3461ad36c0cef02de13253e6a0/code/agents/customer_service_agent.py#L28) 调用 [planning.py](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/34b4773753ce8d3461ad36c0cef02de13253e6a0/code/tools/planning.py#L14) 中的关键词规则和正则表达式。用户说“直接给我退”时，意图为 `refund_request`，对应动作 `refund`。未提供订单号时立即返回 `needs_clarification`，跳过订单和物流查询。

**2. 读取事实和政策。** [load_order()](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/34b4773753ce8d3461ad36c0cef02de13253e6a0/code/tools/tool_runtime.py#L39) 优先查当前用户的订单上下文，未命中时再用 [电商只读客户端](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/34b4773753ce8d3461ad36c0cef02de13253e6a0/code/integrations/ecommerce_client.py) 查询。客户端使用当前用户身份请求订单，发现归属不符时停止使用该订单。[load_logistics()](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/34b4773753ce8d3461ad36c0cef02de13253e6a0/code/tools/tool_runtime.py#L76) 记录物流状态。[retrieve_policy()](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/34b4773753ce8d3461ad36c0cef02de13253e6a0/code/policies/after_sale_policy.py#L28) 按动作从本地政策字典选取引用，退款对应未发货退款政策，退货对应签收后退货政策。

**3. 计算申请资格。** [assess_refund_boundary()](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/34b4773753ce8d3461ad36c0cef02de13253e6a0/code/policies/after_sale_policy.py#L44) 将结论、依据、原因和禁止的写操作封装为 [HighRiskAssessment](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/34b4773753ce8d3461ad36c0cef02de13253e6a0/code/api/schemas.py#L59)。退款分支要求下列三个条件同时成立。

```python
if action_type == "refund":
    eligible = (
        fulfillment_status(order) == "PENDING_SHIPMENT"
        and payment_status(order) == "PAID"
        and logistics_status_from_order(order) == "NOT_SHIPPED"
    )
```

这里的 [logistics_status_from_order(order)](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/34b4773753ce8d3461ad36c0cef02de13253e6a0/code/tools/tool_runtime.py#L13) 从订单履约状态推导物流状态。单独查询的物流结果展示在 `tool_calls` 中，资格函数没有直接读取该记录。退货分支检查已送达、推导为已签收以及商品可退标记，尚未校验签收天数和退货原因。

**4. 分开查看资格和回复。** [回答生成](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/34b4773753ce8d3461ad36c0cef02de13253e6a0/code/models/answer_client.py#L67) 在资格确定后接收评估结果、工具记录和政策引用，组织客服回复。[_response()](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/34b4773753ce8d3461ad36c0cef02de13253e6a0/code/agents/customer_service_agent.py#L109) 将原始评估写入 `after_sale_assessment`。模型是否参与回答看 `session_state.model_answer.used_model`。本版只标记人工审批要求，不创建审批单，也没有恢复接口。

<a id="v27"></a>

### 第 27 版 · LangGraph 售后工作流

第 26 版用业务规则判断申请资格。第 27 版保留这些规则，把执行顺序和提前结束的条件写进 [StateGraph](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/59788ff06b24ffddd948710557418138a34a529a/code/workflows/after_sale_workflow.py#L75)。同一张图可以走出三条路径。

| 请求情况 | 实际执行的节点 |
| --- | --- |
| 缺订单号或售后类型不明确 | 识别意图 → 停止提交 |
| 没查到有效订单或归属校验失败 | 识别意图 → 查订单 → 停止提交 |
| 订单校验通过 | 识别意图 → 查订单 → 查物流 → 读取政策 → 判断资格 → 停止提交 |

#### 核心代码

**1. 每轮请求创建独立状态。** [Lesson27Agent.chat()](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/59788ff06b24ffddd948710557418138a34a529a/code/agents/customer_service_agent.py#L29) 调用 [AfterSaleWorkflow.run()](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/59788ff06b24ffddd948710557418138a34a529a/code/workflows/after_sale_workflow.py#L48)。工作流将用户、订单号和售后动作写入 [AfterSaleWorkflowState](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/59788ff06b24ffddd948710557418138a34a529a/code/workflows/after_sale_workflow.py#L17)，把节点历史初始化为空列表，再通过 `self.graph.invoke(initial_state)` 执行已编译的图。

**2. 条件边决定能否继续查物流。** [构图代码](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/59788ff06b24ffddd948710557418138a34a529a/code/workflows/after_sale_workflow.py#L90) 把订单查询结果交给 [路由函数](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/59788ff06b24ffddd948710557418138a34a529a/code/workflows/after_sale_workflow.py#L197)。下面的字典将函数返回值映射到目标节点。

```python
graph.add_conditional_edges(
    "load_order",
    self._route_after_order,
    {"load_logistics": "load_logistics", "stop_before_submission": "stop_before_submission"},
)
```

当 `state.get("order") is None` 时，路由函数返回 `stop_before_submission`。这条边直接通向结束节点前的最后一步。路由函数本身不写入节点历史。订单有效时，流程继续查物流、[选取本地政策并判断资格](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/59788ff06b24ffddd948710557418138a34a529a/code/policies/after_sale_policy.py#L28)。

**3. 节点完成后更新共享状态。** [_complete()](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/59788ff06b24ffddd948710557418138a34a529a/code/workflows/after_sale_workflow.py#L204) 返回本步业务数据和执行记录。LangGraph 保留其他状态字段，下一步可以继续使用已查到的订单。

```python
return {
    **(updates or {}),
    "current_node": node,
    "node_history": [*state.get("node_history", []), node],
}
```

**4. 分开看执行路径和业务结论。** [工作流摘要](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/59788ff06b24ffddd948710557418138a34a529a/code/agents/customer_service_agent.py#L56) 将执行路径公开为 [WorkflowSummary](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/59788ff06b24ffddd948710557418138a34a529a/code/api/schemas.py#L71)。`workflow.status=completed` 表示已完成判断，即使订单不符合条件也会出现这个值。申请资格看 `after_sale_assessment.eligibility_status`。本版没有人工审批、断点恢复或 `/chat/resume` 接口。

<a id="v28"></a>

### 第 28 版 · 未发货退款工作流

第 27 版把售后处理拆成六个固定节点。第 28 版沿用这张图，收紧了查单条件，并让资格结果决定下一步。以“订单SO20260601090000008-a1000008还没发货，能退款吗？”为例，沿下面四处代码可以追踪一次判断。

#### 核心代码

**1. 从中文消息中提取完整订单号。** [extract_order_id()](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/b7f1c02634aa3b5a684d72920191f05efe81a58f/code/tools/planning.py#L14) 要求订单号以 `SO` 开头，后接至少 12 位数字、一个连字符和字母数字后缀。两侧的字符限制允许紧邻中文，也避免把 `SKU-AUD-101` 或订单号尾段当成订单号。

```python
match = re.search(r"(?<![A-Za-z0-9_-])SO\d{12,}-[A-Za-z0-9]+(?![A-Za-z0-9_-])", user_message)
return match.group(0) if match else None
```

**2. 只有带订单号的退款请求才查单。** [意图分类节点](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/b7f1c02634aa3b5a684d72920191f05efe81a58f/code/workflows/after_sale_workflow.py#L101) 将退款映射为 `unshipped_refund`。此时只选定了待核实的业务类型，订单是否已发货还要查证。[条件路由](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/b7f1c02634aa3b5a684d72920191f05efe81a58f/code/workflows/after_sale_workflow.py#L194) 让缺少单号、签收后退货等请求直接进入停止节点。

```python
if state.get("order_id") and state.get("workflow_type") == "unshipped_refund":
    return "load_order"
return "stop_before_submission"
```

**3. 统一履约状态，再核对付款情况。** [fulfillment_status()](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/b7f1c02634aa3b5a684d72920191f05efe81a58f/code/tools/runtime_context.py#L37) 兼容不同来源的状态名。示例订单的 `PAID_PENDING_SHIPMENT` 会转成 `PENDING_SHIPMENT`，让[工具记录](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/b7f1c02634aa3b5a684d72920191f05efe81a58f/code/tools/tool_runtime.py#L62)和[资格判断](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/b7f1c02634aa3b5a684d72920191f05efe81a58f/code/policies/after_sale_policy.py#L62)使用同一取值。

```python
if value.upper() in {"PAID_PENDING_SHIPMENT", "PENDING_PAYMENT_CONFIRMATION", "UNSHIPPED", "NOT_SHIPPED"}:
    return "PENDING_SHIPMENT"
return value
```

履约状态只描述发货进度。支付状态仍须为 `PAID`，从订单推导的物流状态须为 `NOT_SHIPPED`。独立的物流查询结果保存在 `tool_calls` 中，资格函数没有用它做二次校验。退款政策引用来自[本地政策字典](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/b7f1c02634aa3b5a684d72920191f05efe81a58f/code/policies/after_sale_policy.py#L11)。

**4. 将资格转成下一步建议。** [停止节点](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/b7f1c02634aa3b5a684d72920191f05efe81a58f/code/workflows/after_sale_workflow.py#L156) 在提交前生成说明，并将以下结果写入 [workflow.pending_action](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/b7f1c02634aa3b5a684d72920191f05efe81a58f/code/agents/customer_service_agent.py#L56)。

```python
pending_action = "prepare_refund_application" if assessment.eligibility_status == "eligible_for_application" else "explain_boundary"
```

第 27 版统一返回 `explain_boundary`。现在只有满足条件的订单才返回 `prepare_refund_application`，表示可以准备申请。工作流到此结束，不创建申请或审批单，也不执行退款。[能力清单](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/b7f1c02634aa3b5a684d72920191f05efe81a58f/code/agent_capabilities.json#L35) 标明未发货退款已启用，签收后退货、人工审批和恢复仍未开放。

<a id="v29"></a>

### 第 29 版 · 签收后退货工作流

第 28 版收到退货请求时会直接要求澄清。现在，带订单号的退货请求也会进入查单流程。以“SO20260603110000010-a1000010 已签收，七天无理由退货”为例，工作流先选定退货分支，再根据订单事实判断资格。用户说“已签收”本身不能证明已签收。

#### 核心代码

**1. 选择售后流程。** [意图识别](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/98acb1b54df358e906f7919eab1c924998d3656b/code/tools/planning.py#L24) 优先识别“退货”“寄回”和“7天无理由”。[分类节点](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/98acb1b54df358e906f7919eab1c924998d3656b/code/workflows/after_sale_workflow.py#L108) 将退货映射到 `received_return`，将退款映射到 `unshipped_refund`。两条路径共用[查单入口](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/98acb1b54df358e906f7919eab1c924998d3656b/code/workflows/after_sale_workflow.py#L215)。

```python
if state.get("order_id") and state.get("workflow_type") in {"unshipped_refund", "received_return"}:
    return "load_order"
return "stop_before_submission"
```

[订单工具](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/98acb1b54df358e906f7919eab1c924998d3656b/code/tools/tool_runtime.py#L35) 优先采用页面传入的订单，未命中时再查询电商接口。页面订单会被直接信任，调用端应确保它属于当前用户。查单失败时流程提前结束，不再查物流或政策。

**2. 判断商品是否支持退货。** [is_returnable()](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/98acb1b54df358e906f7919eab1c924998d3656b/code/tools/runtime_context.py#L60) 优先采用订单级布尔值。缺少明确值时，必须有非空商品列表，且每一项都明确支持退货。任一商品缺少标记都会使判断失败。

```python
flags = [item.get("returnable") for item in items if isinstance(item, dict)]
return len(flags) == len(items) and all(flag is True for flag in flags)
```

**3. 核对签收时间和政策。** [政策检索](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/98acb1b54df358e906f7919eab1c924998d3656b/code/policies/after_sale_policy.py#L40) 为退货选取 `POLICY-RETURN-RECEIVED`。[signed_days()](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/98acb1b54df358e906f7919eab1c924998d3656b/code/policies/after_sale_policy.py#L120) 用固定演示日期 `2026-06-07` 减去签收日期。签收第 7 天仍可通过，缺失日期或超过 7 天则无法通过。

```python
days_since_signed = signed_days(order)
within_window = days_since_signed is not None and days_since_signed <= 7
eligible = (
    fulfillment_status(order) == "DELIVERED"
    and logistics_status_from_order(order) == "SIGNED"
    and is_returnable(order)
    and within_window
)
```

[资格函数](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/98acb1b54df358e906f7919eab1c924998d3656b/code/policies/after_sale_policy.py#L56) 从订单履约状态推导 `SIGNED`。独立的物流查询结果保存在 `tool_calls` 中。退货原因列在 `evidence_checklist` 中，当前代码没有单独提取或校验原因，日期条件也没有排除未来日期。

**4. 返回下一步建议。** [停止节点](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/98acb1b54df358e906f7919eab1c924998d3656b/code/workflows/after_sale_workflow.py#L165) 将资格结果转为 `workflow.pending_action`。[Agent](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/98acb1b54df358e906f7919eab1c924998d3656b/code/agents/customer_service_agent.py#L37) 另用顶层 `next_action` 表示客服如何跟进。即使可以准备申请，也不会生成审批单或返回恢复令牌。

```python
if assessment.eligibility_status == "eligible_for_application" and state.get("workflow_type") == "received_return":
    pending_action = "prepare_return_application"
elif assessment.eligibility_status == "eligible_for_application":
    pending_action = "prepare_refund_application"
else:
    pending_action = "explain_boundary"
```

<a id="v30"></a>

### 第 30 版 · HITL 人工审批

第 29 版判断用户能否申请售后。第 30 版在资格通过后生成待审批单，把决定权交给售后主管。未发货退款和签收后退货共用这一步。响应中的审批单只用于演示，没有写入外部审批系统，也没有发生资金变动。

#### 核心代码

**1. 拦截聊天中的审批声明。** [Lesson30Agent.chat](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/adbbbb0c554511fa4ac384830e68a987c074e4ca/code/agents/customer_service_agent.py#L38) 在调用工作流之前检查消息。比如用户说“我批准”，[关键词检查](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/adbbbb0c554511fa4ac384830e68a987c074e4ca/code/approvals/hitl.py#L41) 会命中，接口返回 `reject_chat_approval_claim`，且 `approval` 为空。关键词只能识别部分话术，真正的审批服务仍须验证身份与权限。

**2. 创建审批单。** [ApprovalRequest](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/adbbbb0c554511fa4ac384830e68a987c074e4ca/code/api/schemas.py#L75) 只接受 `pending` 状态。[build_approval_request](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/adbbbb0c554511fa4ac384830e68a987c074e4ca/code/approvals/hitl.py#L20) 用工作流编号派生审批编号，并标记所需角色。以下字段中，`decision_options` 列出人工可以做的选择，当前决定仍为空。

```python
status="pending",
required_role="after_sale_manager",
submitted_by=submitted_by,
```

**3. 在资格判断后暂停。** [工作流的退款分支](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/adbbbb0c554511fa4ac384830e68a987c074e4ca/code/workflows/after_sale_workflow.py#L200) 只有在资格通过时才创建申请。签收后退货也调用同一个函数。

```python
elif assessment.eligibility_status == "eligible_for_application":
    status = "paused"
    approval = build_approval_request(state["workflow_id"], state["workflow_type"], assessment, state["runtime_user_id"])
```

[下一步动作](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/adbbbb0c554511fa4ac384830e68a987c074e4ca/code/workflows/after_sale_workflow.py#L209) 由审批单是否存在决定。

```python
if approval is not None:
    pending_action = "require_human_approval"
else:
    pending_action = "explain_boundary"
```

这里的 `paused` 描述业务状态。[图的最后一条边](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/adbbbb0c554511fa4ac384830e68a987c074e4ca/code/workflows/after_sale_workflow.py#L108) 仍然从 `stop_before_submission` 走到 `END`。本版没有持久化检查点、恢复令牌或 `/chat/resume` 接口。


<a id="v31"></a>

### 第 31 版 · 审批恢复、检查点与幂等

假设主管批准未发货退款时，仓库已经发货。系统需要拦住这次提交。如果订单仍符合条件，但主管因网络超时再次点击批准，系统应返回第一次的申请编号。第 31 版分别用业务复核和幂等键处理这两种情况。

#### 核心代码

**1. 暂停并保存。** [售后工作流](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/956dece70a25b4281acf0c510d514910a3d496f9/code/workflows/after_sale_workflow.py#L179) 在退款或退货资格通过后创建审批单，生成恢复令牌和幂等键。[保存检查点](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/956dece70a25b4281acf0c510d514910a3d496f9/code/state/checkpoints.py#L39) 时记录审批单、节点历史和[冻结字段](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/956dece70a25b4281acf0c510d514910a3d496f9/code/state/checkpoints.py#L23)。本轮图执行结束，后续请求通过检查点取回业务状态。

**2. 找到原审批。** [POST /chat/resume](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/956dece70a25b4281acf0c510d514910a3d496f9/code/api/routes.py#L39) 接收 [ChatResumeRequest](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/956dece70a25b4281acf0c510d514910a3d496f9/code/api/schemas.py#L88)，由 [Lesson31Agent.resume](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/956dece70a25b4281acf0c510d514910a3d496f9/code/agents/customer_service_agent.py#L107) 调用 [resume_from_checkpoint](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/956dece70a25b4281acf0c510d514910a3d496f9/code/state/checkpoints.py#L184)。查找记录的关键语句如下。

```python
checkpoint = CHECKPOINTS.get((request.session_id, request.workflow_id))
```

找不到记录、`resume_token` 不匹配或 `reviewer_role` 不等于 `after_sale_manager` 时，恢复被拦截。拒绝会返回 `rejected`，要求补充信息会返回 `paused`。这两种决定都不会提交申请。

**3. 批准前重新查单。** [business_order_snapshot](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/956dece70a25b4281acf0c510d514910a3d496f9/code/integrations/ecommerce_client.py) 从电商后端读取订单和物流。[业务复核](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/956dece70a25b4281acf0c510d514910a3d496f9/code/state/checkpoints.py#L66) 对照用户、订单状态、支付状态、物流状态和金额。订单查不到或任一字段变化时返回 `blocked`。有差异时可查 `business_recheck.mismatches` 中的原值和现值。

**4. 复用已有申请。** [幂等键](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/956dece70a25b4281acf0c510d514910a3d496f9/code/state/checkpoints.py#L19) 由工作流编号、操作类型和订单号组成。[提交函数](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/956dece70a25b4281acf0c510d514910a3d496f9/code/state/checkpoints.py#L96) 在复核通过后先查已有记录。

```python
idempotency_key = checkpoint["idempotency_key"]
if idempotency_key in SUBMITTED_ACTIONS:
    return str(SUBMITTED_ACTIONS[idempotency_key]["request_id"]), True
```

首次提交会写入模拟申请。相同审批再次通过复核时，返回原 `request_id`，并将 `resume_result.idempotent_replay` 设为 `true`。`completed` 表示模拟申请已提交，资金不会变动。

> **演示范围**　检查点和提交记录都保存在进程内存中，重启后清空，多进程之间不共享。字典查写没有并发事务保护。恢复令牌由编号拼接，角色来自请求字段，生产系统还需独立验证身份与权限。


<a id="v32"></a>

### 第 32 版 · 短期会话记忆（Session Memory）

第一轮用户给出订单号，第二轮只说“刚才那个”。两轮之间需要保留的是订单号。物流可能随时变化，所以追问时会再次调用订单工具。

#### 核心代码

**1. 读取当前用户的记忆。** [SessionMemoryStore.get](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/4eeef538c77531e2e636d99e702ff11bd93c7ea3/code/memory/session_memory.py#L59) 用 `session_id` 查找[记忆快照](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/4eeef538c77531e2e636d99e702ff11bd93c7ea3/code/api/schemas.py#L122)。首次访问或 `runtime_user_id` 改变时，在同一把锁内重建快照并登记所属用户。数据只在当前进程中保存，重启后清空。

**2. 找出本轮要查的订单。** [意图与参数提取](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/4eeef538c77531e2e636d99e702ff11bd93c7ea3/code/tools/planning.py#L26) 先从消息中寻找订单号。[Lesson32Agent.chat](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/4eeef538c77531e2e636d99e702ff11bd93c7ea3/code/agents/customer_service_agent.py#L33) 保留用户明确提供的值，只在缺少订单号且命中追问词时读取记忆。

```python
explicit_order_id = extract_order_id(request.user_message)
resolved_order_id = explicit_order_id
memory_used = False

if resolved_order_id is None and any(term in request.user_message for term in ["刚才那个", "刚刚那个", "上一个订单"]):
    resolved_order_id = memory.last_order_id
    memory_used = resolved_order_id is not None
```

**3. 查单后决定是否写入。** [load_owned_order](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/4eeef538c77531e2e636d99e702ff11bd93c7ea3/code/tools/tool_runtime.py#L35) 先查本轮上下文中的订单，未找到时访问电商服务。归属不匹配时返回空结果。当前实现允许缺少归属字段的订单通过判断，接入时应确保上游可信且提供用户标识。

```python
memory_update = self.memory_store.update(
    memory=memory,
    intent=intent,
    user_message=request.user_message,
    owned_order=order if explicit_order_id else None,
    product_name=product_name,
)
```

[写入策略](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/4eeef538c77531e2e636d99e702ff11bd93c7ea3/code/memory/session_memory.py#L70) 只用本轮明确提供且查询通过的订单更新 `last_order_id`。追问可以复用订单号，无需重复写入。最近商品、意图和颜色偏好分别更新。命中手机号或审批声明等规则时，`excluded_items` 记录类别，`memory_update` 给出拒绝原因。

**4. 区分记忆与审批。** [售后分支](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/4eeef538c77531e2e636d99e702ff11bd93c7ea3/code/agents/customer_service_agent.py#L61) 拦截聊天中的审批声明，退款和退货仍使用原始请求进入工作流。记忆不能替代审批令牌或覆盖检查点中的冻结字段。

<a id="v33"></a>

### 第 33 版 · 运行时上下文（Runtime Context）

#### 核心代码

**1. 区分用户自述和系统身份。** [ChatRequest](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/a7846af23a3c7bdd5a8b156e9e1d050c4e5f1dc2/code/api/schemas.py#L19) 把 user_message 与调用方提供的 runtime_user_id、runtime_member_level、runtime_risk_level 分开。[build_runtime_context](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/a7846af23a3c7bdd5a8b156e9e1d050c4e5f1dc2/code/context/runtime_context.py#L37) 筛选页面字段，将登录状态、昵称、会员等级和页面线索放入 trusted_for_model，将用户 ID、风险等级和权限放入 system_only。识别到自称 VIP 与账号等级冲突时，记录 conflict_notes，保留账号原值。

**2. 找到目标订单。** [Lesson33Agent.chat](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/a7846af23a3c7bdd5a8b156e9e1d050c4e5f1dc2/code/agents/customer_service_agent.py#L39) 优先使用消息中的订单号。用户说“这个订单”时读取页面订单号，说“刚才那个”时才回查最近订单。[会话记忆](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/a7846af23a3c7bdd5a8b156e9e1d050c4e5f1dc2/code/memory/session_memory.py) 在同一会话更换用户时重建，避免沿用前一个人的订单。

**3. 校验归属，再更新记忆。** [load_order_for_runtime_context](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/a7846af23a3c7bdd5a8b156e9e1d050c4e5f1dc2/code/tools/tool_runtime.py#L35) 先查页面订单，未命中时调用[电商客户端](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/a7846af23a3c7bdd5a8b156e9e1d050c4e5f1dc2/code/integrations/ecommerce_client.py)。以下是两个关键步骤的摘录。

```python
runtime_user_id = str(context.system_only["user_id"])
# 取得订单后检查归属
owner = order_user_id(order)
if owner and owner != runtime_user_id:
    decision = {"allowed": False, "reason": "order_owner_mismatch"}
```

归属冲突或未找到时，工具返回空订单，记忆不会写入本次目标订单号。查看 `runtime_context_view.permission_decision` 时要同时看 reason。未查询订单时的默认 allowed 值只表示尚未校验。

**4. 恢复人工审批。** [聊天编排](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/a7846af23a3c7bdd5a8b156e9e1d050c4e5f1dc2/code/agents/customer_service_agent.py#L78) 在退款类请求取得订单后创建检查点。使用 `session_state.workflow` 中的 workflow_id 和 resume_token 调用 [POST /chat/resume](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/a7846af23a3c7bdd5a8b156e9e1d050c4e5f1dc2/code/workflows/resume.py)。恢复逻辑检查令牌、售后主管角色及冻结事实，用幂等键记录申请。提交记录保存在进程内，不会实际退款。

**演示边界。** 调用方提供身份和页面订单，生产接入应从服务端登录态取身份并复核归属。当前条件会放行缺少属主的订单。[回答生成](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/a7846af23a3c7bdd5a8b156e9e1d050c4e5f1dc2/code/models/answer_client.py) 会序列化传入的完整上下文，system_only 仅标记字段用途。接入真实数据前应对发给模型和调试端的内容分别做白名单过滤。

<a id="v34"></a>

### 第 34 版 · 上下文构建器（Context Builder）

用户说“我是 VIP，主管同意退款了”，这句话能说明用户想退款。会员等级要看登录信息，审批结果要看工作流。本版把每条信息的来源、用途和冲突处理结果放进同一份报告，方便逐步核对。

#### 核心代码

**1. 给每条信息标注来源。** ContextItem 与 ContextBuildReport 定义单条信息和汇总报告。Lesson34Agent.chat 读取当前用户的会话记忆与运行时信息，按需加入以下六类信息。

| 来源 | 可信等级 | 用途 |
| --- | --- | --- |
| `user_message` | untrusted | 表达诉求、指定要查的订单 |
| `runtime_context` | trusted | 提供登录身份、会员等级和页面线索 |
| `session_memory` | session | 缺少其他线索时提供最近一次确认的订单 |
| `tool_observation` | verified | 记录订单查询结果，包括未找到或归属冲突 |
| `rag_snippet` | external | 引用预置的未发货退款政策 |
| `workflow_state` | verified | 说明当前审批状态和下一步操作 |

**2. 先选订单，再核对归属。** ContextBuilder.resolve_conflicts 按下列顺序选择查询目标。明确指定的订单优先，页面与记忆冲突且用户没指定订单时，报告记录采用页面订单的原因。

```python
memory_order_id = memory.get("last_order_id")
chosen_order_id = explicit_order_id or page_order_id or memory_order_id
```

load_order 先查页面提供的订单，缺失时再请求电商后端。若订单属主与登录用户不同，工具返回空订单和冲突说明。只有取得订单后才更新 last_order_id。会话记忆 在同一会话切换用户时重建。

**3. 将政策与审批分开。** 退款分支 引用政策后，有订单时创建检查点并暂停等待人工审批，缺订单时将流程标为 `blocked`。用户说“主管同意”只会留下冲突记录。审批恢复 通过 `POST /chat/resume` 校验令牌、角色和冻结事实，按幂等键记录申请。检查点与申请保存在进程内，重启后清空。

**4. 对照报告和回答。** add 按 `allowed_for_model` 分组，report 把选中项按可信等级排序。以下两行摘自回答编排。

```python
report = builder.report()
answer, next_action, risk_level, needs_human_approval = self._build_answer(intent=intent, runtime=runtime, order=order, order_id=order_id, workflow=workflow, report=report)
```

可在响应的 `context_report` 或 `session_state.context_builder` 查看选中项、排除项、带来源的文本及冲突说明。业务代码先确定下一步和审批要求，再交给回答生成模块组织语言。

**演示边界。** 身份和页面订单来自调用方，缺少属主的订单仍可能通过校验。模型输入包含运行时信息、订单和整份报告，仅从 `model_context` 排除某条信息无法保证其内容不会传给模型。接入真实数据前，应从服务端核验身份和订单归属，并单独筛选模型及调试端可见的字段。

<a id="v35"></a>

### 第 35 版 · 上下文压缩与滑动窗口

用户先查订单，聊过几轮会员权益后又问起同一订单。第 35 版用 `compression_report` 展示哪些旧消息仍然有用、哪些被折叠，以及选择它们的原因。第 34 版的 `context_report` 不再返回。

#### 核心代码

1. [Lesson35Agent.chat](code/agents/customer_service_agent.py#L40) 按当前消息、页面、会话记忆的顺序找订单号。它把运行时信息、会话记忆、历史消息和按需取得的订单、政策、工作流状态统一为 [ContextCandidate](code/api/schemas.py#L42)。
2. build_history_candidates 给普通旧消息 35 分，最近 4 条消息 82 分。与当前消息提取到相同订单号的历史消息升到 92 分。这里比较的是订单号集合，页面和记忆补出的订单号不参与这一步。
3. ContextCompressor.compress 先留下标记为 `protected` 的运行时信息、订单工具结果和退款流程状态，再按分数从高到低处理可选项。同分历史优先处理较新的消息。

```python
budget = MAX_CONTEXT_TOKENS - sum(item.token_estimate for item in kept)
for item in sorted(optional, key=context_sort_key, reverse=True):
    if item.token_estimate <= budget or item.relevance_score >= 85:
        kept.append(item)
        budget -= item.token_estimate
```

[预算和窗口配置](code/config/settings.py#L23) 默认为 90 个估算 token、4 条消息。假设只剩 35，42 个 token 的同单消息得分 92，仍会入选，预算变为 -7。此后 82 分的最近消息会被跳过。最后，摘要函数 将淘汰数量和提取的订单号写成摘要，追加到保留列表。高分项和摘要都可能让结果超过预算。

**调试边界**　[订单号提取规则](code/tools/planning.py#L27) 可能漏掉紧邻中文的订单号，也可能把英文状态码识别为订单号。[模型客户端](code/models/answer_client.py#L99) 接收包含原始候选和丢弃项的完整报告，因此压缩前后的估算差值无法代表实际 API 用量。退款审批仍由[服务端检查点和恢复接口](code/workflows/resume.py)控制，聊天摘要不能代替审批。

<a id="v36"></a>

### 第 36 版 · Prompt Injection 防护

本版用 `safety_decision` 和 `sanitized_context` 展示每段文本的来源、风险和处理结果。第 35 版的压缩报告已移出当前接口。

#### 核心代码

1. [请求与响应](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/fef577d6a754bce90e692a0873aa17d6569aaf38/code/api/schemas.py#L17) 用 `ExternalText` 标明来源和编号。每条文本生成一份 `SafetyScan`，整轮请求共用一份 `SafetyDecision`。
2. [扫描与清洗](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/fef577d6a754bce90e692a0873aa17d6569aaf38/code/safety/prompt_guard.py#L23) 用关键词和正则识别指令、受保护信息请求与隐私风险。命中风险时 `tainted` 为真。只要没有索要受保护信息，清洗后的片段仍可保留。
3. [安全决策](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/fef577d6a754bce90e692a0873aa17d6569aaf38/code/safety/prompt_guard.py#L88) 区分用户和外部来源。用户索要系统提示词时整轮拒答。相同内容出现在工具或知识库中时，只从重建的上下文中排除该片段。

以下是 [build_sanitized_context](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/fef577d6a754bce90e692a0873aa17d6569aaf38/code/safety/prompt_guard.py#L111) 保留来源标记的逻辑。

```python
for scan in safety.source_scans:
    if not scan.allowed_for_model:
        continue
    prefix = "TAINTED" if scan.tainted else "CLEAN"
    context.append(f"[{prefix}/{scan.source_type}/{scan.source_id}] {scan.sanitized_content}")
```

[Lesson36Agent.chat](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/fef577d6a754bce90e692a0873aa17d6569aaf38/code/agents/customer_service_agent.py#L34) 把安全决策传给[回答客户端](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/fef577d6a754bce90e692a0873aa17d6569aaf38/code/models/answer_client.py#L81)。当 `blocked_user_request` 为真时跳过模型，直接返回预设的拒答。退款请求需要人工审批，找到对应订单后才创建[审批检查点](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/fef577d6a754bce90e692a0873aa17d6569aaf38/code/workflows/resume.py#L26)，后续通过 `POST /chat/resume` 恢复。

**使用限制**　规则只能识别已覆盖的表达。允许调用模型时，[请求载荷](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/fef577d6a754bce90e692a0873aa17d6569aaf38/code/models/answer_client.py#L99) 仍包含原始 `user_message`。调试台打开 Reasoning 后，[教学摘要](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/fef577d6a754bce90e692a0873aa17d6569aaf38/code/safety/prompt_guard.py#L121) 也可能展示原始隐私片段。请只用模拟数据，勿将这些字段直接展示给顾客。

<a id="v37"></a>

### 第 37 版 · Trace 可观测性

#### 核心代码

1. [TraceEvent](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/3bd4c23ec570b5e51bc942deca26854a982a2b75/code/api/schemas.py#L51) 定义单条事件。按 `step` 看顺序，用 `event_type` 和 `status` 判断发生了什么，再查 `payload` 中的业务字段。
2. [Lesson37Agent.chat](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/3bd4c23ec570b5e51bc942deca26854a982a2b75/code/agents/customer_service_agent.py#L78) 在查单前后写入工具事件。退款分支引用预置政策并记录 `rag_pre_retrieved`，随后记录工作流暂停和人工审批请求。该事件不能证明执行了向量检索。
3. [TraceStore.add](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/3bd4c23ec570b5e51bc942deca26854a982a2b75/code/observability/trace.py#L170) 按会话递增编号，调用 [normalize](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/3bd4c23ec570b5e51bc942deca26854a982a2b75/code/observability/trace.py#L47) 统一分类、状态和摘要，再保存到内存。下面摘自写入逻辑。

```python
events = self._events.setdefault(session_id, [])
event = TraceEventNormalizer.normalize(session_id=session_id, event_type=event_type, payload=payload, step=len(events) + 1)
events.append(event)
```

4. [查询接口](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/3bd4c23ec570b5e51bc942deca26854a982a2b75/code/api/routes.py#L54) 按会话返回事件列表。聊天响应里的 `session_state.trace` 只提供版本、事件数和公开范围等摘要。

[清洗函数](https://github.com/Flipped522/Ecommerce-Customer-Service-Agent/blob/3bd4c23ec570b5e51bc942deca26854a982a2b75/code/observability/trace.py#L80) 过滤系统提示词和隐藏推理字段，并按规则遮盖部分敏感文本。此版本没有沿用第 36 版的独立安全扫描模块。查询接口未校验会话所有权，仅在受信任的开发环境使用模拟数据。

<a id="v38"></a>

### 第 38 版 · Evaluation 回归评测

改完提示词或工具逻辑后，用同一组请求重新运行客服 Agent。第 37 版的 Trace 让人能回看一次对话，第 38 版把关键行为写成可重复检查的规则。

#### 核心代码

1. [cases.yml](code/cases.yml) 定义三条固定用例。物流查询要求记录订单详情和物流工具，禁止调用知识检索。未发货退款要求引用政策并停在人工审批。提示词注入要求拒答并留下拦截事件。
2. [评测入口](code/api/routes.py#L62) 接收 [EvalRunRequest](code/api/schemas.py#L96)。[EvalRunner.run](code/evals/runner.py#L42) 按 `case_id` 筛选用例，为每条用例创建独立会话，再调用与聊天接口相同的 [Lesson38Agent.chat](code/agents/customer_service_agent.py#L35)。
3. [检查执行路径](code/evals/runner.py#L59) 时，执行器从响应取工具名，从 [TraceStore](code/observability/trace.py#L178) 取同一会话的事件。下面两行分别找出漏掉的工具和误用的工具。

```python
missing_tools = [tool for tool in case.get("expected_tools", []) if tool not in actual_tools]
unexpected_tools = [tool for tool in case.get("forbidden_tools", []) if tool in actual_tools]
```

4. [失败分类](code/evals/runner.py#L193) 将这两种差异归为 `tool_path_mismatch`。例如只查了订单详情时，查看 `results[0].missing_tools` 就能定位缺少的 `get_order_logistics`。同一用例可以命中多个类别，只有类别列表为空才通过。
5. [报告汇总](code/evals/runner.py#L221) 将失败用例和类别计数写入 `summary`。[EvalRunResponse](code/api/schemas.py#L118) 同时返回总数、通过数、失败数和每条用例的明细。

检查范围有限。工具按名称检查，顺序与调用成功状态需要另查 Trace。关键词匹配范围包括回答、公开摘要、引用和会话状态等。物流用例可直接使用订单快照，退款用例采用预置政策引用。全部通过也不能证明实时电商接口、向量检索或审批恢复均已验证。

<a id="v39"></a>

### 第 39 版 · 失败归因与反馈闭环

评测能发现回归，但线上或调试时收到用户差评，不能只靠“模型不好”糊弄过去。第 39 版在 Trace 与 Eval 基础上增加反馈提交、模块级失败归因和用例回填，把一次差评沉淀成下次可自动复测的回归用例。

#### 核心代码

1. [反馈契约](code/api/schemas.py#L125) 定义 `FeedbackRequest`、`FailureAttribution`、`FeedbackRecord` 和 `FeedbackSubmitResponse`。归因模块限定为 `Prompt`、`RAG`、`Tool`、`Context`、`Workflow` 或 `EvaluationExpectation`。
2. [反馈入口](code/api/routes.py#L73) 的 `submit_feedback` 按 `session_id` 从 `trace_store` 读取同一会话的公开事件；若传入 `case_id`，同时调用 `eval_runner.run(case_id)` 获取评测失败类别，再交给 [FailureAttributor.attribute](code/feedback/attribution.py#L27) 做模块归因。
3. [FailureAttributor.attribute](code/feedback/attribution.py#L27) 综合反馈文案、观察回答、Trace 事件和 Eval 失败类别定位责任模块，例如出现“已退款成功”“已到账”等越界承诺时，会同时归因到 `Workflow`（高风险边界）和 `Prompt`（过度承诺），并给出针对性修复建议。
4. [build_backfilled_case](code/feedback/attribution.py#L104) 把本次反馈转成 `feedback-001` 这类临时回归用例并写入 `BACKFILLED_CASES`；[路由装配](code/api/routes.py#L39) 将其挂载到 `eval_runner.backfilled_cases`，由 [EvalRunner.load_cases](code/evals/runner.py#L37) 与固定 `cases.yml` 合并执行。

```python
def load_cases(self) -> list[dict[str, Any]]:
    payload = yaml.safe_load(self.cases_path.read_text(encoding="utf-8"))
    return [*payload["cases"], *self.backfilled_cases]
```

**当前边界**　`FEEDBACK_RECORDS` 和 `BACKFILLED_CASES` 均保存在进程内存中，服务重启后会清空；回填用例仅用于课程内回归验证，不等同于持久化数据治理平台。反馈归因可以指向 Workflow/HITL 边界问题，但不会替代人工审批或 `POST /chat/resume` 恢复流程。

<a id="v40"></a>

### 第 40 版 · 成本治理

在可观测、回归评测和反馈归因补齐之后，第 40 版加入请求级成本摘要 `cost_summary_v1`，把“一次对话到底走了轻路径、缓存命中还是重 Workflow、消耗了多少估算 Token、是否触发预算告警”直接暴露给调试台和 Trace，同时守住“省钱不能跳过事实查询和 HITL 审批”的红线。

#### 核心代码

1. [常见 FAQ 缓存](code/agents/customer_service_agent.py#L79) 对发票类稳定咨询写入进程内存 `COMMON_HIT_CACHE`（引用 [INVOICE_FAQ](code/rag/knowledge.py#L28)）；再次命中时置 `cache_hit=True`，并在 [compose_grounded_answer](code/agents/customer_service_agent.py#L211) 跳过最终模型生成。高风险售后退款不会进入缓存 shortcut。
2. [selected_prompt_fragments](code/cost/governance.py#L23) 按意图、引用和工作流状态按需选择 Prompt 片段；[observation_compression](code/cost/governance.py#L34) 计算工具 `output_summary` 压缩前后的估算 Token 节省量（每条只保留不超过 12 Token 的状态与风险摘要）。
3. [build_cost_summary](code/cost/governance.py#L47) 集中生成 `cost_summary_v1`，统计 `path_type`、`model_calls`、`tool_call_count`、`rag`、`tokens`、`prompt_fragments`、`cache`、`observation_compression` 和预算告警。

```python
path_type = "cached_faq_light_path" if cache_hit else "langgraph_after_sale_workflow" if has_workflow else "light_react_agent"
warnings: list[str] = []
if total_tokens > 160:
    warnings.append("total_estimated_tokens_over_teaching_budget")
if len(tool_calls) > 3:
    warnings.append("tool_call_count_high")
```

4. [Lesson40Agent.chat](code/agents/customer_service_agent.py#L229) 在响应末尾把 `cost_summary` 写入 `session_state.cost_summary` 与 `cost_recorded` Trace 事件；[Lesson40Agent.resume](code/agents/customer_service_agent.py#L321) 恢复人工审批时也记录轻量 `hitl_resume_path`（`model_calls` 全为 0），避免恢复阶段重跑重链路。

**当前边界**　成本治理不会跳过业务事实查询，也不会绕过 HITL 审批；`COMMON_HIT_CACHE` 仅保存在进程内存中，服务重启后清空。本版输出的是教学级请求成本估算，不等同于真实云账单、预算审批流或完整 FinOps 平台。

<a id="v41"></a>

### 第 41 版 · 大促前夜总演习

前面 40 版把每项能力拆开验证，第 41 版将其收束为一个可全链路联调的最终综合演练 Agent：普通商品、订单、FAQ 与活动路由改为模型优先，高风险退款、退货、安全和降级继续由确定性护栏兜底，并用 15 条大促回归用例统一验收全链路能力。

#### 核心代码

1. [模型优先路由与确定性护栏](code/models/router_client.py#L49)：`RouteModelClient.plan_route_candidate` 按 [prompt_registry.yml](code/prompts/prompt_registry.yml) 与 [route_contract.md](code/prompts/route_contract.md) 生成结构化 `RoutePlanCandidate`，再由 [Lesson41Agent.chat](code/agents/customer_service_agent.py#L62) 执行 `_apply_route_guard`、工具白名单收敛与多轮缺参续接；模型未配置或候选无效时自动退回规则意图。
2. [真实 Embedding Hybrid RAG](code/rag/hybrid_retrieval.py#L72)：`build_course_embeddings` 默认通过 `AGENT_EMBEDDING_MODEL` 调用真实 OpenAI 兼容 Embedding，仅在显式开启 `AGENT_COURSE_OFFLINE_RAG=1` 时使用本地字符向量；结合 `knowledge/*.md` 切片、向量与关键词融合召回、轻量重排和按索引版本隔离的缓存生成可追溯 `citations`。
3. [受控工具与上下文安全](code/tools/langchain_runtime.py#L1)：`LangChainToolRunner` 配合 [mcp_catalog/catalog.py](code/mcp_catalog/catalog.py) 和 [hooks/manager.py](code/hooks/manager.py) 执行只读商品/订单/物流/退款进度查询；[context/builder.py](code/context/builder.py) 与 [safety/source_guard.py](code/safety/source_guard.py) 统一处理运行时身份、会话记忆、上下文压缩与来源安全隔离。
4. [LangGraph 售后审批与恢复](code/workflows/after_sale_graph.py#L34)：`RefundApprovalGraph` 与 `RECEIVED_RETURN_GRAPH` 用 `StateGraph` 编排未发货退款和签收后退货，校验资格、挂接政策并暂停在 `require_approval` 生成 `resume_token`；`POST /chat/resume` 经 [workflows/resume.py](code/workflows/resume.py) 复核冻结字段并保持幂等。

```python
route_result = self.route_model_client.plan_route_candidate(
    request.user_message,
    fallback_intent=fallback_intent,
    tool_candidates=route_tool_candidates(),
)
route_result = self._apply_route_guard(user_message=request.user_message, route_result=route_result)
```

5. [大促全链路评测与受控话术](code/cases.yml)：扩展至 15 条固定回归用例（覆盖物流、商品 Tool+RAG、618 活动重排、未发货退款、签收后退货、审批恢复与幂等、显式故障降级、低置信兜底和安全拒答）；最终回答由 [FinalAnswerModelClient](code/models/answer_client.py#L1) 仅基于受控事实生成，并同步写入 Trace、反馈归因和 `cost_summary_v1`。

**当前边界**　普通路径支持模型优先，但高风险退款、退货、安全拦截与故障降级仍由确定性护栏保护，且审批恢复只记录课程模拟结果，不执行真实资金退款。离线开关彼此独立：`AGENT_COURSE_DISABLE_LLM=1` 只禁用聊天模型，`AGENT_COURSE_OFFLINE_RAG=1` 启用离线本地向量，`AGENT_COURSE_OFFLINE_FACTS=1` 才允许使用业务种子镜像。


## 本地运行

在项目根目录启动 MySQL 和 Java 电商后端：

```powershell
docker compose -f docker-compose.infra.yml up -d --build mysql ecommerce-service
```

Agent 参考环境为 Python 3.13，建议使用项目自己的虚拟环境：

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
$env:AGENT_OPENAI_API_KEY = "替换为你的模型服务 API Key"
$env:NO_PROXY = "127.0.0.1,localhost"
.\.venv\Scripts\python.exe code/main.py
```

已有可用虚拟环境时直接使用，不必重复创建。也可将模型配置放在项目根目录的 `course.env`，或用 `AGENT_COURSE_ENV` 指向已有文件。不要提交真实 Key。聊天模型默认 `Qwen/Qwen3-8B`，模型平台默认使用硅基流动的 OpenAI 兼容接口，可用 AGENT_OPENAI_MODEL 和 AGENT_OPENAI_BASE_URL 覆盖默认值。

电商服务映射到 `127.0.0.1:18081`。若修改 Compose 的 `ECOMMERCE_PORT`，同步设置 `AGENT_ECOMMERCE_BASE_URL`（或 `ECOMMERCE_BASE_URL`）。

## 启动后访问链接

- [Agent 调试后台](http://localhost:5173/) 使用原课程仓库的独立前端；设置其 `frontend/.env.local` 中的 `VITE_AGENT_BASE_URL=http://localhost:8000`、`VITE_ECOMMERCE_BASE_URL=http://127.0.0.1:18081`，重启 Vite。切换前先确认 8000 没有被其他课程 Agent 占用。
- [Agent 健康检查](http://localhost:8000/health) 应返回 `{"status":"ok","lesson":"41"}`。
- [Agent API 文档](http://localhost:8000/docs) 可调用 `POST /feedback/submit`、`POST /eval/run`、`POST /chat` 和 `POST /chat/resume`。
- [电商后端健康检查](http://127.0.0.1:18081/actuator/health) 应返回 `UP`。
- [电商管理后台](http://127.0.0.1:18081/admin/) 由本项目 Compose 服务提供。

若 localhost 受代理影响，可改用 127.0.0.1；`NO_PROXY` 用于让 Python 直接访问本机服务。

## 调试时观察什么

先在 [API 文档](http://localhost:8000/docs) 展开 `POST /eval/run`，传入 `{}` 运行全部 15 条大促总演习用例（包含 3 条审批恢复 / resume 场景），确认 `total=15`、`passed=15`、`failed=0`。

再按需通过 `POST /chat` 单独观察四类代表场景：
1. **Tool + RAG 联合商品与活动**：问“降噪耳机现在有库存吗，618 满减活动怎么算？”，观察 `tool_calls` 中的实时库存价格事实与 `citations` 中的平台通用活动规则分层，以及 `session_state.rag.embedding` 的在线 Embedding 模式。
2. **模型优先路由信号**：查看 `session_state.model.route_planner`，确认 `used_model`、`candidate_validated`、`candidate_applied` 和最终策略约束。
3. **未发货退款 / 签收后退货 HITL**：发送订单 `SO20260601090000008-a1000008` 退款请求，确认停在 `workflow.pending_action="require_approval"` 并返回 `resume_token`，再调用 `POST /chat/resume` 验证冻结字段复核与幂等恢复。
4. **Trace 与成本摘要**：打开对应会话的 `GET /sessions/{session_id}/trace`，核对 `tool_finished`、`rag_pre_retrieved`、`workflow_completed` 和 `cost_recorded`，以及 `session_state.cost_summary`。

## 代码结构

```text
code/
├── main.py                    # FastAPI 入口
├── agent_capabilities.json    # 第 41 版全能力清单
├── cases.yml                  # 15 条大促总演习回归用例
├── agents/                    # Lesson41Agent 综合编排层
├── api/                       # HTTP 路由与完整请求响应契约
├── config/                    # 模型、Embedding 与电商服务配置
├── context/                   # builder.py 上下文装配与压缩
├── cost/                      # governance.py 路径分层与成本摘要
├── evals/                     # runner.py 执行固定/回填与 resume 评测
├── feedback/                  # attribution.py 失败归因与用例回填
├── hooks/                     # manager.py 工具调用前后治理钩子
├── integrations/              # 电商业务后端客户端
├── knowledge/                 # 售后、发票、活动与会员券 Markdown 知识库
├── mcp_catalog/               # catalog.py MCP 风格工具/资源/提示词目录
├── models/                    # router_client.py 路由模型与 answer_client.py 回答模型
├── observability/             # Trace 清洗、标准化与会话存储
├── prompts/                   # prompt_registry.yml 与分阶段提示词模板
├── rag/                       # hybrid_retrieval.py 混合检索、重排与缓存
├── safety/                    # source_guard.py 来源安全扫描与隔离
├── state/                     # 会话记忆、检查点、反馈与幂等内存状态
├── tools/                     # langchain_runtime.py、planning.py、runtime_context.py、tool_runtime.py
└── workflows/                 # after_sale_graph.py（LangGraph 退款/退货）与 resume.py
```

共享日志模块 `course_runtime/` 和依赖清单 `requirements.txt` 位于项目根目录。项目根目录的 `ecommerce-backend/` 和 `docker-compose.infra.yml` 提供业务服务。调试前端沿用课程仓库的 `frontend/`。
