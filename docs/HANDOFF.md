# 交接：给下一个本地 session

写于 2026-12-17，2026-12-27 更新（OmniFocus 登录打通，对着真实数据验证过）。读完这一页就可以开工；细节查 [PRD](PRD.md) 和 [架构](ARCHITECTURE.md)。

## 和用户协作的约定

- 用中文回复。
- 需要用户做选择时，给选择题，不要问开放问题。
- 主分支是 `main`（2026-12-28 起；之前的工作都在 `claude/epic-edison-c0v13a` 上，已全部合入）。新工作从 `main` 拉分支，PR 合到 `main`。不要未经要求就开 PR。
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
| 分发、心跳、账 | 完成；86 个测试通过（用假 app）；心跳对着真实 OmniFocus 和 Craft 双向跑通过 |
| Craft 适配器 | 完成；心跳对着真实 Craft 页面双向跑通过 |
| 每日简报 | 完成；对着真实 Craft 发布过；任务块会登记进账 |
| OmniFocus 适配器 | 完成；2026-12-27 登录成功，读、建、双向勾选、重复任务都对着真实数据验证过 |
| 模型调用（识别、挑前三件） | 2026-12-28 真调通：Haiku 5.5，识别日期正确、前三件合理；4 次调用 $0.00085，估每月约 $0.04（低于 PRD 的 $0.25）。正式运行已打开（`[llm] enabled = true`，前三件由模型挑，失败时按紧急程度）。key 是 Console 个人 key（`sk-ant-usr-` 开头，扣 Max 附带的每月 $100 API 额度），在 `~/.config/homecenter/env`；**个人 key 约 30 天过期（这把到 2027-01-27 左右）**，到期前换新或改用服务账号的 key |
| RSS 来源 | 代码完成；没抓过真实的源 |
| 入口 | 只有命令行 |
| 定时运行、部署 | 先跑在用户的 Mac 上（`homecenter run` + launchd，正式配置，2026-12-28 起）；Cypress/Docker 没做 |
| 事件带动的同步（如付款到账 → 任务完成） | 没做 |
| YNAB 等第二个扩展例子 | 没做 |

## 本地起步

```bash
uv sync
uv run pytest                       # 应该是 86 passed
cp config.example.toml config.toml  # 按需修改
export CRAFT_MCP_URL=...            # 向用户要，不要写进文件
export ANTHROPIC_API_KEY=...        # 仅当 config.toml 里 [llm] enabled = true

uv run homecenter blocks            # 列出简报可用的积木
uv run homecenter brief --dry-run   # 不写 Craft，只打印
uv run homecenter add "周五前交报告"
uv run homecenter sync
```

## 建议的顺序

### 1. OmniFocus 登录与真实数据验证（2026-12-27 已完成）

- 连接器跑在 Cypress（`ssh wenhan@Cypress`）上，systemd 服务 `omnifocus-mcp-http.service`，环境变量在 `~/.config/omnifocus-mcp/http.env` 和 `sync.env`。`OMNIFOCUS_HTTP_ALLOWED_REDIRECTS` 已含两个地址。
- 本机 `config.toml` 的 `redirect_uri` 是 `https://omnifocus.luckycoffee.cc/homecenter/callback`；令牌在 `data/tokens/omnifocus.json`。用户的 `CRAFT_MCP_URL` 在 `~/.config/homecenter/env`（600），由 `~/.zshenv` 加载。`login` 只读要登录的那个服务器的配置，不需要它。
- 本机 uv 的全局设置指向公司内网镜像，不在内网时 `uv sync` 会失败：用 `UV_DEFAULT_INDEX=https://pypi.org/simple uv sync`，之后 `uv run --no-sync ...`。
- 写入验证用 `data/config.test.toml`（不进仓库），它的账在 `data-test/`（与正式账分开；`data-test/tokens` 是指向 `data/tokens` 的链接，令牌共用）：简报只收 OmniFocus 项目 `homecenter-test` 的任务，发到 Craft 文档「homecenter 临时测试（可删）」。测试任务都是虚构的（测试C–F）。
- 验证结果：`brief --dry-run` 逐行核对没有漏读读错；`add` 建任务并取到 id；OmniFocus 勾 → Craft 跟着勾；Craft 勾 → OmniFocus 完成；重复任务见下。
- 修掉的 bug：同时连两个服务器时退出崩溃（关闭顺序要和打开相反）；重复任务（见下）。

**重复任务（已定，已实现）**：完成一次后，连接器把完成的那一次列成 `<id>.0`（带完成日期），原 id 留给下一次（日期后移）。连接器拒绝替人完成重复任务。规则：
- 某 id 有今天完成的 `<id>.N` → 今天这一次算完成，传给 Craft。只看今天，所以明天简报里的下一次不会被误勾。
- 在 Craft 勾了没完成的重复任务，或取消勾选今天已完成的重复任务 → OmniFocus 不接受，心跳把 Craft 的改动撤回并提示一次（用户选的「撤回」）。适配器用 `refused` 告诉心跳「永远写不进」，心跳不再无限重试。

**刷新令牌续期（2026-12-27 修好并实测）**：原来每次运行都是新进程，令牌文件只写「有效 3600 秒」不写何时拿到，SDK 当它没过期，带旧令牌请求，收到 401 后直接要浏览器登录，刷新令牌根本没用上。现在：
- 令牌文件多存 `obtained_at`；启动时据此告诉 SDK 到期时间，过期就先用刷新令牌换（没有 `obtained_at` 的旧文件当作已过期）。
- 令牌看着没过期却被拒（时钟不准、被提前作废）：标记过期，再试一次；还不行才报「需要先登录」。无人值守时这个提示现在能正确出现（原来是 SDK 的「No callback handler」）。
- 写令牌文件先写临时文件再替换，心跳和简报同时换令牌也不会写坏；连接器对刚换掉的刷新令牌有 60 秒宽限，两个同时换都能成功。
- 实测：旧文件 → 自动换新并存下；马上再跑不重复换；把 `obtained_at` 往前改 2 小时 → 用存下的新刷新令牌再换成功；放一个假的访问令牌 → 401 后重试换新成功。

**OmniFocus 的延迟**：连接器从 Omni Sync Server 读，缓存最多 30 秒。慢在 app：改动要等 app 上传；连接器写入不会触发 Omni 的推送，app 要等自己定时同步才拉到。Mac 上可以用 AppleScript `tell application "OmniFocus" to tell default document to synchronize` 立刻同步。

**Mac 定时同步（2026-12-28 已装）**：`~/Library/LaunchAgents/local.homecenter.omnifocus-sync.plist`，每 120 秒在 OmniFocus 开着时运行上面那句（不会启动它），日志在 `~/Library/Logs/homecenter-omnifocus-sync.log`。卸载：`launchctl bootout gui/$(id -u)/local.homecenter.omnifocus-sync` 再删掉这个文件。第一次运行时用户在 macOS 里允许了 osascript 控制 OmniFocus。实验：homecenter 经连接器建一条测试任务，Mac 4–33 秒内被定时任务拉到；Mac 同步完会经 Omni 的推送叫醒 iPhone，iPhone 没刷新也出现了（只观察了一次）。前提是 Mac 醒着、OmniFocus 开着。考虑过改成「Cypress 有改动时经 SSH 通知 Mac 立刻同步」（Mac 主动连 Cypress 等消息），用户决定保持每 2 分钟：工作时挂公司 VPN 可能连不上 Cypress 的 SSH，而定时同步只需要连得上 Omni 的同步服务器。

**为什么不让连接器自己发推送（2026-12-27 调研，已决定不做）**：推送服务器是 `push.omnigroup.com:443`。本地反汇编 OmniFocus 4.10.3 的 `XMLData.framework` 看到：`GET /push?groupID=…&deviceID=…&payload=…&pushBack=…`，没有请求体，也没有鉴权头。群组 ID 在同步数据库的设置项 `OFMRemoteNotificationGroupID` 里，连接器读得到。但 `deviceID` 必须是向 `/register-device` 登记过的设备，连接器没有。真要发，就是冒充 OmniFocus 调 Omni 没公开、明确不支持第三方的接口，而且 Omni 警告可能弄坏数据库，所以没有试发。改用上面的 Mac 定时同步，让真正登记过的 app 去发推送。

**连接器的完成写法**：连接器原来完成任务时只整条重写任务、不更新上级项目，app 里会显示「删除线 + 空圈」且留在剩余列表。已在单独的 session 里修好并部署到 Cypress（`omnifocus-mcp-sync` 仓库）。

### 2. 真调一次模型

设好 `ANTHROPIC_API_KEY`，`[llm] enabled = true`，试 `add` 一句带日期的话和简报的「前三件」。看 `llm.py` 的 `recognise` 和 `select` 返回是否合理。上线后记录实际用量，和 PRD 里约 0.25 美元一个月的估算对比。

### 3. 定时运行和部署

**已在 Mac 上跑起来（2026-12-28）**：`homecenter run` 常驻，`deploy/macos/install.sh` 装成 launchd agent（`local.homecenter.run`，开机自启、退出自动重启），日志 `~/Library/Logs/homecenter.log`，`install.sh uninstall` 卸载。用正式 `config.toml`，简报发到 Craft 每日笔记。
- 心跳间隔可变：1 分钟起，安静一次翻倍，白天封顶 15 分钟、夜里 60 分钟（`schedule.py`）。以下情况回到 1 分钟：传过去了变化、写入失败或被拒、有待补建、有新的事进账（如另一个进程 `add`）、刚发了或推迟了简报。
- 简报每天 7 点（配置的时区，现在是温哥华）起发一次；电脑 7 点在睡觉就醒来后补发。定时运行时有任何服务器连不上就推迟、下一拍再试，不记成已发（手动 `homecenter brief` 照旧能发多少发多少）。
- 这是起因：Mac 合盖时每 15 分钟会「暗唤醒」约 10 秒，第一次运行就在这种半醒状态下连 OmniFocus 失败，却把一份没有任务的简报发了出去。已修，并手动重发了当天的简报。睡眠用墙上时钟计算，醒来后按时继续。
- 已知：Mac 是公司电脑，睡着或挂 VPN 时可能连不上。之后搬到 Cypress（Docker）。

原计划跑在用户的服务器上，用 Docker。对外形态还没定（PRD 待定问题 8）：自己包办定时和 Telegram，还是做成 MCP server 让 n8n 或 Hermes 调用。动手前给用户出选择题。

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
  sync.py             心跳：看 → 比 → 传（被拒就撤回）→ 记；全部一致才记账；不调用模型
  llm.py              只有这里调用模型
  brief/              简报：来源、步骤、目的地三种积木，LangGraph 串起来
  cli.py              add、sync、brief、login、blocks
tests/                test_core.py（分发、同步、适配器），test_brief.py，test_auth.py（令牌续期）
docs/diagrams/        架构图；改 build.py 后运行 python build.py && node render.cjs
```

心跳的几条规则是有意的，不要改掉：某处连不上就跳过；写失败不记账、下次重试；某 app 永远不接受的改动撤回到它的状态；冲突时按 `[sync] priority`（默认 OmniFocus）；「不见了」不传播给其他 app；状态说不准就不动。

## 外部留下的东西

- Craft 里的文档「homecenter 架构与配置」是给用户看的架构说明，带三张图。架构有变时同步更新它。
- Craft 的测试文档里有几页测试用的简报和一页「同步实验」，留着。
- OmniFocus 服务器上有一个名为 `probe` 的未登录客户端注册，是探查时留下的，无害，用户已知道。另有两个名为 `homecenter` 的注册，本机令牌用的是 2026-12-27 那个。
- OmniFocus 项目 `homecenter-test` 和里面的虚构任务（含每日重复的测试E、测试F）是验证用的，留着。

## 做 Craft 相关改动时省时间的事实

- 命令里的 JSON 用单引号包住，内容里的撇号写成 `\u0027`。
- 图片块可以直接给网址，Craft 会转存；图片至少 100×100 像素。
- 代码块的 `language` 不认 `toml`，用 `other`。
- 表格用 Markdown 建，底色和列宽用 `tableFormatting`。
- 改任务状态：`blocks update --json '[{"id":..,"taskInfo":{"state":"done"}}]'`，可以一次改多条。
- 不清楚时运行 `blocks learn <主题>` 看 Craft 自带的说明。
