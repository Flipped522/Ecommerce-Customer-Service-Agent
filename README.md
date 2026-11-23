# 电商客服 Agent

这是一个电商客服原型。脚本将客服指令和顾客问题发送给聊天模型，并在终端显示模型生成的回复。

当前入口是 `code/main.py`。脚本把客服指令放在 `system` 消息里，把顾客问题放在 `user` 消息里，再从模型返回的数据中提取回复正文。默认示例询问降噪耳机的活动优惠能否与会员券叠加。

## 本地运行

在项目根目录打开 PowerShell，安装依赖并运行脚本。

~~~powershell
python -m pip install httpx
$env:AGENT_OPENAI_API_KEY = "替换为你的模型服务 API Key"
python code/main.py
~~~

如需切换模型服务，可以设置 `AGENT_OPENAI_BASE_URL` 和 `AGENT_OPENAI_MODEL`。默认使用硅基流动的接口和 `Qwen/Qwen3-8B` 模型。运行成功后，客服回复会显示在终端。
