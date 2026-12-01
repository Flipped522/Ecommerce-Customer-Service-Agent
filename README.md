# 电商客服 Agent

当前为第 12 版。Agent 在生成引用前检查检索证据的置信度，证据不足时提示补充信息或建议转人工。每轮聊天还会返回固定问题集的 RAG 质量摘要。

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
- [健康检查](http://localhost:8000/health) 应返回 `{"status":"ok","lesson":"12"}`。
- [API 文档](http://localhost:8000/docs) 可直接发送聊天请求。
- [能力声明](http://localhost:8000/capabilities) 供调试后台显示当前课程支持的功能。

如果课程后端已占用 `8000`，先停止那个后端，再运行本项目。

## 验证聊天接口

打开 API 文档，展开 **POST /chat → Try it out**，粘贴以下请求，再点 **Execute**。

```json
{
  "session_id": "demo-12",
  "runtime_user_id": "U1001",
  "runtime_member_level": "gold",
  "user_message": "签收七天内，耳机包装配件都在，能无理由退货吗？"
}
```

模型配置可用时，该请求应返回 HTTP `200`，意图为 `refund_request`。

- `answer` 是客服回复。证据通过置信门槛时，核对回复是否反映引用里的退货条件。证据不足时，观察客服是否引导补充信息。
- `session_state.rag.mode` 应为 `quality_checked_vector_retrieval`。对照 `raw_retrieved_count` 和 `retrieved_count` 查看候选及保留数量，再用 `top_score`、`confidence_level` 和 `low_confidence_action` 确认本轮走的分支。
- `session_state.rag_quality` 对应调试后台的「RAG 质量检查」，包含固定用例总数、通过数、平均 Recall@K 和平均 Precision@K。
- `citations` 记录本轮通过质量判断后保留的片段。查看 `source_path`、`chunk_id` 和 `snippet`，核对它们是否支持回复中的退货条件。
- `cost_summary` 记录输入、输出和总 Token 的本地估算，以及输入消息字符数。

在调试后台也可以直接查看成本摘要。可用 `AGENT_COURSE_INPUT_CNY_PER_1K` 和 `AGENT_COURSE_OUTPUT_CNY_PER_1K` 分别设置每千输入和输出 Token 的估算单价，单位为人民币。

## 代码结构

| 文件 | 职责 |
| --- | --- |
| `code/main.py` | 组装 FastAPI 应用，启动聊天服务。 |
| `code/api/routes.py` | 注册 `/chat`、`/health` 和 `/capabilities`。 |
| `code/api/schemas.py` | 定义聊天接口、知识片段、向量命中、引用、成本摘要和 RAG 质量检查的数据结构。 |
| `code/agents/customer_service_agent.py` | 编排候选检索、置信度判断、意图识别、引用生成、回答分支和质量摘要。 |
| `code/knowledge/` | 保存售后、商品、物流、订单、支付、发票、会员、活动和投诉规则。 |
| `code/rag/knowledge_base.py` | 解析 Markdown 章节、构建切片并筛选检索候选。 |
| `code/embeddings/client.py` | 调用 Embedding 接口并缓存文本向量。 |
| `code/rag/retrieval.py` | 缓存知识向量，计算相似度并选取候选片段。 |
| `code/rag/quality.py` | 判定低置信，运行固定用例并汇总指标。 |
| `code/rag_quality_cases.json` | 保存固定问题、预期片段和兜底预期。 |
| `code/models/llm_client.py` | 发送模型消息并提取回复正文。 |
| `code/config/settings.py` | 读取模型配置、能力声明和知识路径，定义 Embedding 配置、切片参数、候选召回阈值和低置信阈值。 |
| `code/cost/observer.py` | 估算 Token 和费用。 |
