# 架构

需求见 [PRD.md](PRD.md)。这份文档说明代码怎么组织，以及怎么往里加东西。

## 一句话

这个项目做两件事：**一件事分发到多个 app**，以及**让各处的同一件事保持同步**。两件事中间靠一本**账**连着：分发时记下「这几处是同一件事」，同步时按这本账去对。

```
            ┌──────────── 分发 dispatch ────────────┐
  进来一段话 → 识别种类 → 按规则准备动作 → 确认一次 → 各 app 各建一条
                                                        │ 记下关联
                                                        ▼
                                                 ┌─────────────┐
                                                 │  账 ledger   │  一件事 ↔ 它在各 app 里的那几条
                                                 └─────────────┘
                                                        ▲ 读关联，写回新状态
            ┌──────────── 同步 sync（心跳）──────────┐  │
  每隔几分钟 → 看各 app 现在的状态 → 和账上的比 → 把变化写到其他 app
```

往里加东西只有两个口子：

- **接一个 app**：在 `apps/` 里写一个适配器类，三个方法。
- **加一个种类**：在配置里写一条 `[[kinds]]`，不改代码。

每日简报是建在这上面的一个功能：它把今天的任务放到 Craft，并把每个任务块登记进账，所以简报里的勾选能和 OmniFocus 同步。

## 目录

```
src/homecenter/
  apps/             每个 app 一个适配器
    base.py         适配器要会的三件事；Link（一件事在一个 app 里的那一条）
    omnifocus.py
    craft.py
  ledger.py         账：SQLite。things / links / pending，以及简报记录
  kinds.py          种类：从配置读规则，把识别出的字段填进各 app 的动作
  dispatch.py       分发：识别 → 计划 → 确认 → 执行 → 记关联；失败的排队重试
  sync.py           心跳：看 → 比 → 传 → 记
  llm.py            用模型的两处：识别，和简报里的 llm 步骤
  brief/            每日简报
    blocks/         简报的积木：来源、加工、去向
    sections.py     简报的一节
    pipeline.py     LangGraph 流程：fetch → assemble → publish → record
    render.py       Brief → Markdown，或带样式的 Craft 块
  mcp_client.py     连一个 MCP server；OAuth 登录和令牌保存
  config.py         读 config.toml；密钥从环境变量取
  cli.py            命令行入口
```

核心是 `apps/`、`ledger.py`、`kinds.py`、`dispatch.py`、`sync.py` 这五处，加起来几百行。`dispatch` 和 `sync` 只认识 `apps/base.py` 里的接口，不知道任何具体的 app；测试里用的全是假 app。

## 适配器：接一个 app

```python
class App(Protocol):
    name: str
    async def create(self, payload: dict) -> Link          # 分发用：建一条
    async def states(self, links: list[Link]) -> dict[str, str]   # 同步用：这些条目现在的状态
    async def set_state(self, changes: list[tuple[Link, str]]) -> set[str]   # 同步用：写入新状态，返回没写成的
```

- 状态只有三种：`open`、`done`、`gone`。每个 app 自己的说法由适配器翻译（Craft 的 todo/done/canceled，OmniFocus 的 completed/dropped）。
- `states` 要用尽量少的请求。OmniFocus 一次取回全部未完成任务；只有账上的任务不在其中时，才多问一次「最近完成或放弃的」。Craft 每个简报页一次请求。
- 说不准的不要说：`states` 里没出现的条目，心跳这一轮不碰它。只有确定不在了才报 `gone`。
- `create` 收到不认识的键要报错，这样种类规则里写错的键会被发现。

写好之后在 `cli.py` 的 `ADAPTERS` 里登记一行，配置里加 `[servers.<名字>]`，它就能出现在任何种类的 `actions` 里，也自动参加同步。

## 种类：加一种事

```toml
[[kinds]]
name = "bill"
describe = "需要我付款的账单：水电、信用卡、订阅"     # 给模型看，用来识别
fields = ["payee", "amount", "due", "link"]           # 要提取的字段
title = "付{payee}"                                   # 这件事在账上和确认消息里叫什么
actions = [
  { app = "omnifocus", title = "付{payee}", due = "{due}", note = "{amount} {link}" },
  { app = "ynab", payee = "{payee}", amount = "{amount}", date = "{due}" },
]
```

- 每个 action 除 `app` 之外的键交给那个 app 的适配器，值里的 `{字段}` 用识别结果替换；替换后为空的键不设置。
- 多于一个 action 的种类默认先确认一次，`confirm = true / false` 可以指定。
- 不写任何种类时内置一个 `todo`：一句话进 OmniFocus 收件箱，不确认。
- 模型认不出种类时按 `todo` 处理。没开模型时一律按 `todo`，原话当标题。
- 种类里写了不存在的 app，会在启动时报错。

## 分发

`Dispatcher.handle(text, source=...)` 走完整条路：

1. **去重**：带 `source`（如 `gmail:<邮件 ID>`）的，同一个来源只处理一次。
2. **识别**：模型判断种类并提取字段。这是唯一调用模型的地方。
3. **计划**：种类规则把字段填成每个 app 的动作。
4. **确认**：需要确认的，把整个计划交给一个回调，回一次是或否。命令行里是终端提问；以后 Telegram 接的是同一个回调。
5. **执行并记账**：逐个 app 创建，成功的记一条关联。某个 app 失败不影响其他；失败的动作存进 `pending`，下次 `sync` 时重试。

## 同步：心跳

`heartbeat(ledger, apps, today, priority)` 一次做四步，全程不调用模型：

1. **看**：每个 app 一次请求，取账上那些条目现在的状态。只看还在同步范围内、且至少有两处副本的事。
2. **比**：和账上记的上次状态比。变了的副本里，取 `priority` 最靠前的 app 的状态为准（默认 OmniFocus）。
3. **传**：把这个状态写到其余不一致的副本，每个 app 一批。
4. **记**：一件事的所有副本都一致了，才把新状态记进账。

第 4 步放在最后，是为了写失败时不丢变化：账没更新，下一次心跳还会看到同一个变化再传一次。几种情况的处理：

| 情况 | 处理 |
|---|---|
| 某个 app 这次连不上 | 跳过它，其余照常；它的变化留到下次 |
| 写入失败 | 不记账，下次重试；先改的那一边不会被改回去 |
| 两边都改了且不一样 | `priority` 靠前的赢 |
| 一处副本不见了 | 记为 `gone`，以后不再看它；**不会**把「删除」传给其他 app |
| 状态说不准 | 这一轮不动 |
| 账上没变化但几处不一致 | 按 `priority` 靠前的修复 |

同步范围：每条关联有一个「同步到哪天」。简报里的任务块同步到简报当天为止，第二天的新简报会重新登记；OmniFocus 那一条没有期限。

现在只同步「完成 / 未完成」。PRD 里说的另一种同步「事件带动」（如付款到账 → 任务完成）还没做，打算作为种类规则的一部分加进来。

## 每日简报

简报是 `brief/` 下的一条 LangGraph 直线流程：

1. `fetch`：所有来源同时取。
2. `assemble`：从上到下执行每一节的加工步骤（同时去重），再填用 `from` 汇总的节。
3. `publish`：交给去向（Craft 或终端）。
4. `record`：记下这份简报列了什么；再读回发布的页面，把每个任务块和它对应的 OmniFocus 任务登记进账。

同一天重新发布会整页替换，所以 `homecenter brief` 在发布前先跑一次心跳，把旧页面上勾过的带回 OmniFocus。

每一节的写法（来源 + 加工步骤）和全部积木见 `config.example.toml` 里的注释，或运行 `homecenter blocks`。规则：显示顺序即配置顺序；一个条目只出现一次，上面的节占了，下面的节不再列；一节出错只影响它自己；配置写错在开始前报出来。

## 简报在 Craft 里的样子

`render.py` 里的 `render_craft_blocks` 产出 Craft 的块 JSON，用到这些 Craft 特性：

| 元素 | 用法 |
|---|---|
| 卡片页、主题、字体、封面图 | 整页的风格；封面每天从 Unsplash 换一张。都在 `[brief.destination]` 里配置 |
| 居中的说明文字 | 页首一行摘要：日期、星期、各节条数 |
| 彩色提示框 | 「今天先做这三件」，每条下面一行小字写理由或截止情况 |
| 彩色标签 | 任务所属的项目；同一个项目始终是同一种颜色 |
| 红色高亮 | 今天截止和已逾期 |
| 任务块 | 可勾选的任务，链接回 OmniFocus |
| 链接卡片 | `cards` 形态的节，比如新闻 |
| 分隔线 | 各节之间 |

样式失败不会影响简报内容：主题或封面设不上时，页面照常发布。

简报里的任务是真正的 Craft 任务块，链接里带 OmniFocus 任务 ID，后面的双向同步靠这个 ID 对应两边。

## 连接与鉴权

- 每个 MCP server 在配置的 `[servers.<名字>]` 下，`auth` 是 `none` 或 `oauth`。
- OAuth：运行一次 `homecenter login <名字>`，在浏览器里授权，之后令牌存在 `data/tokens/<名字>.json`（权限 600），无人值守运行时自动续期。
- 连不上的 server 不会让整次运行失败，只会让依赖它的部分跳过或显示错误。

## 模型在哪里用

两处，都可以关掉：

- **识别**：分发时判断种类、提取字段。每件事一次。
- **简报的 `llm` 步骤**：按你在配置里写的要求挑选和概括。

没开模型或调用失败时，识别退回 `todo`，`llm` 步骤原样放行。心跳从不调用模型。

## 还没做的

- **入口**：现在只有命令行的 `homecenter add`。Telegram、Gmail、Slack 都还没接；它们接的是同一个 `Dispatcher.handle`。
- **定时**：心跳和每天的简报现在要手动运行（`homecenter sync`、`homecenter brief`），还没有常驻进程和部署。
- **事件带动的同步**，以及 OmniFocus 和 Craft 之外的适配器。
- **重复任务**：OmniFocus 里完成一个重复任务后的行为还没对着真实数据验证过。

## 运行

```bash
uv sync
cp config.example.toml config.toml
export CRAFT_MCP_URL='...'            # Craft 的 MCP 链接
uv run homecenter login omnifocus     # 只需一次；先按 PRD 第 7 节批准回调地址
uv run homecenter add "周五前交报告"   # 分发一件事
uv run homecenter sync                # 跑一次心跳
uv run homecenter brief --dry-run     # 打印简报，不发布
uv run homecenter brief               # 发布到 Craft
uv run pytest
```
