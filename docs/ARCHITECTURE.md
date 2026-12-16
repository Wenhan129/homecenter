# 架构

需求见 [PRD.md](PRD.md)。这份文档说明代码怎么组织，以及怎么往里加东西。

## 一句话

没有「新闻模块」「邮件模块」这种专用功能。只有四类通用**积木**，一条**流程**就是在配置里把它们串成一条直线：

| 积木 | 回答的问题 | 现有的 |
|---|---|---|
| 来源 source | 内容从哪来 | `omnifocus`、`rss` |
| 加工 step | 对内容做什么 | `filter`、`unseen`、`sort`、`top`、`llm` |
| 去向 destination | 结果发到哪 | `craft`、`stdout` |
| 触发 trigger | 什么时候跑 | 还没做；现在靠命令行手动跑 |

每日简报是第一条流程：

```
  每一节： 来源 ──▶ 加工 ──▶ 加工 ──▶ …  ┐
  每一节： 来源 ──▶ 加工 ──▶ …           ├──▶ 一份简报 ──▶ 去向 ──▶ 记录
  汇总节： 取自别的节 ──▶ 加工 ──▶ …     ┘                (Craft)   (SQLite)
```

想加内容（比如新闻）不需要写代码：加一节，选一个来源，串几个加工步骤。想接一个新 app 才需要写代码，而且只写一个来源类，现有的加工步骤和去向直接能用在它上面。

流程只能是一条直线，不做分支和循环。这是故意的：配置要能一眼看懂。

## 目录

```
src/homecenter/
  model.py          Task / Item / Section / Brief，各层之间传的数据
  config.py         读 config.toml；密钥从环境变量取
  store.py          SQLite：每天的简报列了什么、发布到了哪
  mcp_client.py     连一个 MCP server、调工具；OAuth 登录和令牌保存
  connectors/       每个 app 一个：把 MCP 工具包成 Python 方法
    omnifocus.py
    craft.py
  blocks/           积木
    registry.py     注册表：类型名 → 类；配置里的选项就是类的构造参数
    sources.py      来源
    steps.py        加工
    destinations.py 去向
  sections.py       简报的一节：一个来源加一串加工，或者汇总别的节
  render.py         Brief → 纯 Markdown，或带样式的 Craft 块
  llm.py            `llm` 步骤用的那一次模型调用
  pipeline.py       LangGraph 流程：fetch → assemble → publish → record
  cli.py            命令行入口
```

依赖方向只有一个：`cli → pipeline → sections → blocks → connectors → mcp_client`。来源不知道去向是谁，去向不知道内容从哪来。

## 各层之间传的是什么

所有积木之间只传一种东西：`Item` 的列表。一个 `Item` 是简报里的一行：

| 字段 | 含义 |
|---|---|
| `key` | 这个东西的身份，跨节、跨天不变。任务是 `omnifocus:<任务 ID>`，文章是 `rss:<链接>` |
| `title`、`url` | 显示的标题和链接 |
| `tag` | 标题旁的小标签：任务的项目、文章的来源站点 |
| `note` | 标题后的说明：截止情况，或模型写的一句话 |
| `body` | 给模型读的较长原文，不显示 |
| `checkable`、`done` | 是否是可勾选的任务 |
| `task` | 如果来自 OmniFocus，带着原任务的日期、状态、是否标记 |

因为大家说同一种话，任何加工步骤都能接在任何来源后面。

## 简报的一节

配置里每个 `[[brief.sections]]` 是一节。它的内容有三种来法，必须且只能选一种：

```toml
source = { type = "omnifocus" }     # 从一个来源取
from   = ["today", "flagged"]       # 汇总别的节已经选出的条目
text   = "固定的一句话"              # 固定文字
```

然后是 `steps`，按写的顺序依次执行。其余的键：`title`（必填）、`name`（给别的节引用，默认等于标题）、`icon`、`layout`（`list` 普通列表、`focus` 重点提示框、`cards` 链接卡片、`digest` 标题加概括）、`exclusive`。

规则：

- **显示顺序就是配置里的顺序。**
- **一个条目只出现一次。** 上面的节列出的条目，会先从下面的节的输入里拿掉，再执行下面那一节的步骤，所以 `top` 取到的条数是去重之后的。用 `from` 汇总的节不占用条目（「今天先做这三件」里的任务，在「今天」里仍然出现）。想让某一节不占用，设 `exclusive = false`。
- **一节出错只影响它自己**，那一节显示一行错误，其余照常。
- **配置写错会在开始前报出来**，指明是哪一节、哪个积木、哪个选项，不会跑到一半才发现，也不会悄悄忽略拼错的选项。

### 例：今天

```toml
[[brief.sections]]
name = "today"
title = "今天"
source = { type = "omnifocus" }
steps = [
  { type = "filter", any = [{ due = "today" }, { planned = "today" }] },
  { type = "sort", by = "urgency" },
]
```

### 例：新闻（不写代码）

```toml
[[brief.sections]]
title = "今日要闻"
layout = "digest"
source = { type = "rss", feeds = ["https://example.com/feed.xml"] }
steps = [
  { type = "unseen" },
  { type = "llm", prompt = "挑出与 AI 和加拿大本地有关的，每条一句话概括", limit = 5, rewrite = true },
  { type = "top", n = 5 },
]
```

## 现有的积木

`homecenter blocks` 会列出当前注册的全部类型和选项，以它为准。

### 来源

| 类型 | 给出什么 | 选项 |
|---|---|---|
| `omnifocus` | 全部未完成的任务（一次运行只取一次，各节共用） | `include_project_roots` |
| `rss` | 几个 RSS/Atom 源的最新条目；个别源失败会跳过 | `feeds`、`per_feed` |

### 加工

| 类型 | 做什么 | 选项 |
|---|---|---|
| `filter` | 只留符合全部条件的 | `due`/`planned`（`today`、`overdue`、`upcoming`、`any`、`none`）、`flagged`、`status`、`started`、`tags`、`exclude_tags`、`carried_from`（上一份简报里这些节列过的）、`any`（几组条件满足一组即可） |
| `unseen` | 去掉以前的简报里出现过的 | 无 |
| `sort` | 排序 | `by`：`urgency`（截止早的在前，其次已标记的）或 `title` |
| `top` | 只留前 n 条 | `n` |
| `llm` | 把条目和你写的要求交给模型，由它挑选、排序、加一句说明 | `prompt`、`limit`、`rewrite`（是否允许改写标题：新闻用 `true`，任务用 `false`） |

### 去向

去向实现一个方法：`publish(brief, previous_ref, ctx) -> ref`，自己决定怎么渲染。返回的 `ref` 存进 SQLite，同一天再跑时传回来，去向据此替换旧内容而不是重复追加。

| 类型 | 做什么 | 选项 |
|---|---|---|
| `craft` | 写成当天每日笔记顶部的一张卡片页；重跑时替换旧页 | `theme`、`font`、`cover_query`、`parent` |
| `stdout` | 打印成纯 Markdown，`--dry-run` 用它 | 无 |

## 加一个积木

一个积木是一个注册了类型名的类。**配置里的选项就是构造函数的参数**，所以选项写错会直接报错。

接一个新 app（来源）：

```python
# src/homecenter/blocks/sources.py
@sources.register("heptabase_cards")
class HeptabaseCards:
    """Cards changed recently. Narrow them down with steps."""

    def __init__(self, days: int = 7):
        self.days = days

    async def fetch(self, ctx: Context) -> list[Item]:
        cards = await ctx.heptabase.recent_cards(self.days)
        return [Item(key=f"heptabase:{c.id}", title=c.title, url=c.url, body=c.text) for c in cards]
```

加一种加工：

```python
# src/homecenter/blocks/steps.py
@steps.register("dedupe_titles")
class DedupeTitles:
    """Drop items whose title repeats an earlier one."""

    async def apply(self, items, ctx):
        seen, kept = set(), []
        for item in items:
            if item.title not in seen:
                seen.add(item.title)
                kept.append(item)
        return kept
```

写完就能在配置里用 `{ type = "heptabase_cards", days = 3 }` 和 `{ type = "dedupe_titles" }`，不用改别处。如果新 app 说的是 MCP，另在 `connectors/` 里加一个把工具包成方法的类，并在 `Context` 上加一个字段。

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

## 流程

`pipeline.py` 用 LangGraph 把四步连成一条线：

1. `fetch`：所有来源同时取。
2. `assemble`：从上到下执行每一节的步骤（同时去重），再填用 `from` 汇总的节。
3. `publish`：交给去向。
4. `record`：把这份简报列了什么记进 SQLite，供明天的 `unseen` 和 `carried_from` 用。

选 LangGraph 是为了后面的收集流程，那里需要中途停下来等我在 Telegram 上确认，再接着跑。

## 模型在哪里用

只有 `llm` 步骤会调用模型，要求是你在配置里写的那句 `prompt`。没开模型或调用失败时，这一步原样放行，那一节照常出现，所以后面通常跟一个 `top` 来限制条数。默认配置完全不调用模型。

## 连接与鉴权

- 每个 MCP server 在配置的 `[servers.<名字>]` 下，`auth` 是 `none` 或 `oauth`。
- OAuth：运行一次 `homecenter login <名字>`，在浏览器里授权，之后令牌存在 `data/tokens/<名字>.json`（权限 600），无人值守运行时自动续期。
- 连不上的 server 不会让整次运行失败，只会让依赖它的节显示错误。

## 以后怎么长

这些还没有代码，先记下打算怎么放，免得到时候改动现有结构。

**更多流程，同一套积木。** 收集（F2–F4）也是一条直线：来源（Telegram 消息、Gmail、Slack）→ 加工（`llm` 提炼待办、去掉处理过的）→ 去向（Telegram 确认 → OmniFocus 收件箱）。届时要加的是几个来源、一两个去向，以及让流程在等确认时停下来；加工步骤大多复用现有的。配置会从现在的单个 `[brief]` 变成多条命名的流程。

**触发。** 每条流程配一个触发：定时（简报每天 7 点）、收到消息（Telegram）、轮询（Gmail、Slack）。

**同步不是流程，是另一种东西。** 双向同步没有「来源到去向」的方向，所以不硬塞进上面的模型，单独设计：

- 每个 app 一个**同步适配器**，只有两个能力：列出它那边的任务和勾选状态；把某个任务设为完成或未完成。
- 一段共用的**比对逻辑**：拿两边现在的状态和 SQLite 里上次同步时的状态比，判断是哪边改的；两边都改了以 OmniFocus 为准。
- 配置里写的是「哪两个适配器之间同步」。以后要加 Heptabase 或别的 app，只加一个适配器，比对逻辑不动。
- 两边靠 `Item.key` 对应，这也是简报里每个任务块都带着 OmniFocus 任务 ID 的原因。

## 运行

```bash
uv sync
cp config.example.toml config.toml
export CRAFT_MCP_URL='...'            # Craft 的 MCP 链接
uv run homecenter login omnifocus     # 只需一次
uv run homecenter blocks              # 列出全部积木和它们的选项
uv run homecenter brief --dry-run     # 打印，不发布
uv run homecenter brief               # 发布到 Craft
uv run pytest
```
