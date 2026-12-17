# 交接：给下一个本地 session

写于 2026-12-17。之前的工作都在云端 session 里做，有些事只能在本地或服务器上做，留到了现在。读完这一页就可以开工；细节查 [PRD](PRD.md) 和 [架构](ARCHITECTURE.md)。

## 和用户协作的约定

- 用中文回复。
- 需要用户做选择时，给选择题，不要问开放问题。
- 不要未经要求就开 PR。分支是 `claude/epic-edison-c0v13a`。
- 定位已定：**一件事分发到多个 app + 同步同一件事**。要做的是这套机制和两个扩展口（接一个 app、加一个种类）。账单、YNAB、新闻都只是例子，不要当成必做功能去做。
- Craft 里的测试页面不要删。
- 简报的样式「慢慢调」，不是当前重点。

## 不能进仓库的东西

这个仓库是公开的。

- **Craft 的 MCP 链接本身就是密钥**（不用登录就能读写）。只从环境变量 `CRAFT_MCP_URL` 读，不要写进任何会提交的文件。提交前检查：`git grep "mcp.craft.do/links"` 应该没有结果。
- 令牌存在 `data/tokens/*.json`，`data/`、`config.toml`、`.env` 都已在 `.gitignore` 里。
- 测试里用编造的任务，不要用用户真实的任务名。

## 现在的状态

| 部分 | 状态 |
|---|---|
| 分发、心跳、账 | 完成；55 个测试通过（用假 app） |
| Craft 适配器 | 完成；心跳对着真实 Craft 页面双向跑通过 |
| 每日简报 | 完成；对着真实 Craft 发布过；任务块会登记进账 |
| OmniFocus 适配器 | 代码完成；**没登录成功过，没对着真实数据跑过** |
| 模型调用（识别、挑前三件） | 代码完成；**没有 API key，一次都没真调过** |
| RSS 来源 | 代码完成；没抓过真实的源 |
| 入口 | 只有命令行 |
| 定时运行、部署 | 没做 |
| 事件带动的同步（如付款到账 → 任务完成） | 没做 |
| YNAB 等第二个扩展例子 | 没做 |

## 本地起步

```bash
uv sync
uv run pytest                       # 应该是 55 passed
cp config.example.toml config.toml  # 按需修改
export CRAFT_MCP_URL=...            # 向用户要，不要写进文件
export ANTHROPIC_API_KEY=...        # 仅当 config.toml 里 [llm] enabled = true

uv run homecenter blocks            # 列出简报可用的积木
uv run homecenter brief --dry-run   # 不写 Craft，只打印
uv run homecenter add "周五前交报告"
uv run homecenter sync
```

## 建议的顺序

### 1. 打通 OmniFocus 登录（本地才做得了，最先做）

OmniFocus 的 MCP 服务器是用户自己的，源码在私有仓库 `Wenhan129/omnifocus-mcp-sync`。它只接受已批准的回调地址，而且必须是 https，所以 `http://localhost` 不行。步骤（详见 PRD 第 7 节）：

1. 用户在运行那个服务器的地方设环境变量并重启：
   `OMNIFOCUS_HTTP_ALLOWED_REDIRECTS=https://claude.ai/api/mcp/auth_callback,<第二个 https 地址>`
   设了会覆盖默认值，所以 claude.ai 的地址要一起写上。第二个地址用 PRD 里写的那个。
2. 在 `config.toml` 的 `[servers.omnifocus]` 里把 `redirect_uri` 设成第二个地址。
3. `uv run homecenter login omnifocus`，在浏览器里登录，把跳转后地址栏里的完整网址粘贴回终端（页面显示找不到是正常的）。

登录后逐项验证，这些都还没验证过：

- `brief --dry-run` 能读到真实任务；按行解析（`apps/omnifocus.py` 的 `parse_tasks`）对真实输出没有漏行。
- `add` 能建任务，并从回复里取到 id。
- 心跳：在 OmniFocus 勾掉 → Craft 简报里跟着打勾；反过来也行。
- **重复任务**勾掉后会怎样（可能生成新的一条，id 变化），没有处理过，要看实际行为再决定。
- 刷新令牌在无人值守下能续上（访问令牌 1 小时，刷新令牌 60 天，每次刷新换新）。

写真实 OmniFocus 之前先和用户确认用哪个测试任务或项目，不要动现有任务。

### 2. 真调一次模型

设好 `ANTHROPIC_API_KEY`，`[llm] enabled = true`，试 `add` 一句带日期的话和简报的「前三件」。看 `llm.py` 的 `recognise` 和 `select` 返回是否合理。上线后记录实际用量，和 PRD 里约 0.25 美元一个月的估算对比。

### 3. 定时运行和部署

心跳白天每 5 分钟一次，简报每天早上 7 点（温哥华时间）。跑在用户的服务器上，用 Docker。对外形态还没定（PRD 待定问题 8）：自己包办定时和 Telegram，还是做成 MCP server 让 n8n 或 Hermes 调用。动手前给用户出选择题。

### 4. Telegram 入口

发一句话 → 识别 → 回一条确认 → 分发。`Dispatcher` 已经有 `confirm` 回调的位置。调研过 python-telegram-bot（它的 JobQueue 也能用来跑心跳）。

### 5. 之后

- 用第二个适配器检验扩展性（PRD 里倾向用账单 + YNAB 做例子，待定问题 12）。
- Gmail、Slack 入口。做这一步时把识别分成两层：第一层只做判断，可换成 Jev；第二层提取和写文字仍用语言模型。接入前先用几十条真实消息实测漏报率（PRD「成本控制」和待定问题 14）。
- 事件带动的同步。

里程碑顺序本身还标着待定（PRD 待定问题 13）。

## 代码怎么读

```
src/homecenter/
  apps/base.py        适配器协议：create、states、set_state；状态 open / done / gone
  apps/omnifocus.py   按行解析查询结果
  apps/craft.py       通过 craft_read / craft_write 两个工具，传一条命令字符串
  ledger.py           账：things、links、pending，加简报记录（SQLite）
  kinds.py            种类 = 提取哪些字段 + 分发到哪些 app 的模板；内置 todo
  dispatch.py         识别 → 计划 → 确认一次 → 各 app 建 → 记关联；失败的进 pending
  sync.py             心跳：看 → 比 → 传 → 记；全部一致才记账；不调用模型
  llm.py              只有这里调用模型
  brief/              简报：来源、步骤、目的地三种积木，LangGraph 串起来
  cli.py              add、sync、brief、login、blocks
tests/                test_core.py（分发、同步、适配器），test_brief.py
docs/diagrams/        架构图；改 build.py 后运行 python build.py && node render.cjs
```

心跳的几条规则是有意的，不要改掉：某处连不上就跳过；写失败不记账、下次重试；冲突时按 `[sync] priority`（默认 OmniFocus）；「不见了」不传播给其他 app；状态说不准就不动。

## 外部留下的东西

- Craft 里的文档「homecenter 架构与配置」是给用户看的架构说明，带三张图。架构有变时同步更新它。
- Craft 的测试文档里有几页测试用的简报和一页「同步实验」，留着。
- OmniFocus 服务器上有一个名为 `probe` 的未登录客户端注册，是探查时留下的，无害，用户已知道。

## 做 Craft 相关改动时省时间的事实

- 命令里的 JSON 用单引号包住，内容里的撇号写成 `\u0027`。
- 图片块可以直接给网址，Craft 会转存；图片至少 100×100 像素。
- 代码块的 `language` 不认 `toml`，用 `other`。
- 表格用 Markdown 建，底色和列宽用 `tableFormatting`。
- 改任务状态：`blocks update --json '[{"id":..,"taskInfo":{"state":"done"}}]'`，可以一次改多条。
- 不清楚时运行 `blocks learn <主题>` 看 Craft 自带的说明。
