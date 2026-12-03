# 电商客服 Agent

当前为第 16 版。客服 Agent 用带版本的知识索引执行混合检索，为稳定规则问题提供有引用的回答，并复用符合条件的检索结果。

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

## 核心代码

1. [构建知识索引和缓存键](code/rag/index_cache.py)。根据知识片段生成索引版本。缓存键包含索引版本、检索场景、归一化后的改写问题、允许主题和关键词。
2. [执行检索与缓存读写](code/rag/hybrid_retrieval.py)。已有缓存通过复检就直接返回命中片段。否则执行向量和关键词召回，再合并结果。只有最高分达标且所有命中片段均为 `current` 或 `reference` 时才写入缓存。
3. [编排客服回答](code/agents/customer_service_agent.py)。`chat()` 将本轮检索计划和索引传给检索函数，用可靠片段生成引用和回答，并返回索引及缓存调试字段。缓存保存检索命中的片段及分数，回答仍在每轮生成。

## 本地运行

在项目根目录打开 PowerShell。课程参考环境为 Python 3.13。

```powershell
python -m pip install -r code/requirements.txt
$env:AGENT_OPENAI_API_KEY = "替换为你的模型服务 API Key"
python code/main.py
```

默认使用硅基流动，聊天模型为 `Qwen/Qwen3-8B`，Embedding 模型为 `Qwen/Qwen3-Embedding-4B`。可通过 `AGENT_OPENAI_BASE_URL` 设置服务地址，并通过 `AGENT_OPENAI_MODEL` 和 `AGENT_EMBEDDING_MODEL` 分别设置两个模型。也可以沿用项目根目录的 `course.env`，或通过 `AGENT_COURSE_ENV` 指向已有配置文件。请将真实 Key 保存在本地。

## 启动后访问链接

- [课程调试后台](http://localhost:5173/) 由原课程仓库的前端提供，需要单独运行。默认连接本项目的 `http://localhost:8000`。
- [健康检查](http://localhost:8000/health) 应返回 `status: ok`、`lesson: "16"` 和当前 `index_version`。
- [API 文档](http://localhost:8000/docs) 可直接发送聊天请求。
- [能力声明](http://localhost:8000/capabilities) 供调试后台显示当前课程支持的功能。

如果课程后端已占用 `8000`，先停止那个后端，再运行本项目。

## 验证聊天接口

在 API 文档中展开 **POST /chat → Try it out**，提交示例请求。

```json
{
  "session_id": "demo-16",
  "runtime_user_id": "U1001",
  "runtime_member_level": "gold",
  "user_message": "电子发票通常多久能准备好？"
}
```

- 看 `session_state.rag.plan` 中的 `allowed_topics`、`rewritten_query` 和 `keyword_terms`，确认检索范围与两路输入。
- 对照 `vector_chunk_ids` 和 `keyword_chunk_ids` 看两路候选，再用 `source_scores` 和 `matched_chunk_ids` 看最终分数和通过置信度判断的片段。
- 在同一个后端进程中连续提交两次相同请求。如果首轮缓存为空且检索结果符合缓存条件，`session_state.rag.cache.cache_hit` 会从 `false` 变成 `true`。可对照 `cache_key`、`cacheable` 和 `session_state.rag.index.version`。
- 用 `citations[].snippet` 核对发票规则。实际订单的发票状态需要业务核验。

## 代码结构

| 文件 | 职责 |
| --- | --- |
| `code/main.py`、`code/api/routes.py` | 启动 FastAPI 并提供健康检查、能力声明和聊天接口。 |
| `code/agent_capabilities.json`、`code/api/schemas.py` | 声明索引缓存能力并定义 API、检索计划、知识索引和缓存条目。 |
| `code/agents/customer_service_agent.py` | 编排检索、置信度判断和回答，并返回调试字段。 |
| `code/knowledge_chunks.json`、`code/rag/knowledge_base.py` | 保存并加载带主题标签的知识片段。 |
| `code/rag/index_cache.py` | 构建和重建知识索引，生成缓存键并判断检索结果是否可缓存。 |
| `code/rag/planning.py`、`code/config/settings.py` | 生成检索计划并配置召回数量和置信度阈值。 |
| `code/embeddings/client.py`、`code/rag/hybrid_retrieval.py` | 获取向量、执行两路召回并合并评分。 |
| `code/rag/prompting.py`、`code/models/llm_client.py` | 生成引用、组装提示词并调用聊天模型。 |
