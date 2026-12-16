# 架构

需求见 [PRD.md](PRD.md)。这份文档说明代码怎么组织，以及怎么往里加东西。

## 一句话

每日简报是一条流水线：若干**插槽**各自取内容，合成一份简报，交给一个**出口**按自己的方式渲染并发布。插槽和出口都是可替换的；配置文件决定用哪些、按什么顺序。

```
        ┌─ 插槽 omnifocus_today ─┐
配置 ──▶├─ 插槽 omnifocus_next  ─┤──▶ 去重 ──▶ 派生 ──▶ 出口 ──▶ 记录
        ├─ 插槽 rss             ─┤            (focus)  (Craft)   (SQLite)
        └─ 插槽 ...             ─┘
```

## 目录

```
src/homecenter/
  model.py        Task / Item / Section / Brief，各层之间传的数据
  config.py       读 config.toml；密钥从环境变量取
  store.py        SQLite：每天的简报列了什么、发布到了哪
  mcp_client.py   连一个 MCP server、调工具；OAuth 登录和令牌保存
  connectors/     每个 app 一个：把 MCP 工具包成 Python 方法
    omnifocus.py
    craft.py
  slots/          插槽
    base.py       Slot 基类、注册表
    tasks.py      OmniFocus 任务类插槽
    focus.py      「今天先做这三件」
    feeds.py      备注、RSS
  sinks/          出口：Craft、标准输出
  render.py       Brief → 纯 Markdown，或带样式的 Craft 块
  llm.py          需要模型的少数步骤
  pipeline.py     LangGraph 流水线
  cli.py          命令行入口
```

依赖方向只有一个：`cli → pipeline → slots / sinks → connectors → mcp_client`。插槽不知道出口是谁，出口不知道内容从哪来。

## 插槽

一个插槽是一个注册了类型名的类，贡献简报里的一节。它有两个钩子，都可选：

- `collect(ctx)`：取自己的内容。所有插槽并发执行。
- `derive(ctx, sections)`：在全部 `collect` 之后执行，能看到其他插槽取到的内容。用于从别的节算出来的节，比如「今天先做这三件」。

规则：

- **显示顺序就是配置里的顺序。**
- **一个条目只出现一次。** 每个条目有一个 `key`（任务是 `omnifocus:<任务 ID>`）；排在前面的插槽先占，后面的插槽里相同 `key` 的条目被去掉。派生类插槽设 `exclusive = False`，不参与占用。
- **一个插槽出错只影响它自己那一节**，那一节显示一行错误，其余照常。
- **每个插槽可以有 `limit`**，控制自己最多列几条。
- **插槽只说内容，不管长相。** 它用 `layout` 声明这一节是哪种形态（`list` 普通列表、`focus` 重点、`cards` 链接卡片），用 `icon` 给一个图标；具体画成什么样由出口决定。

### 加一个插槽

写一个类：

```python
# src/homecenter/slots/weather.py
from .base import Slot, SlotContext, register

@register("weather")
class Weather(Slot):
    """One-line forecast. Option: `city`."""

    default_title = "天气"

    async def collect(self, ctx: SlotContext):
        forecast = await fetch_forecast(self.options["city"])
        return self.section(text=forecast)
```

在 `slots/__init__.py` 里导入这个模块，然后在配置里加一项：

```toml
[[brief.slots]]
type = "weather"
city = "Vancouver"
```

配置项里除 `type`、`name`、`title` 之外的键都会进 `self.options`。同一种类型可以出现多次，用不同的 `name` 区分。

### 现有插槽

| 类型 | 内容 | 需要 |
|---|---|---|
| `focus` | 从任务类插槽里挑出最该先做的几件；`mode = "rules"` 按截止日排，`"llm"` 让模型挑并给理由 | 其他任务插槽 |
| `omnifocus_today` | 今天到期或计划在今天的任务 | OmniFocus |
| `omnifocus_carryover` | 已逾期的，以及上一份简报里列过但还没完成的 | OmniFocus、SQLite |
| `omnifocus_flagged` | 已标记且可以开始的任务 | OmniFocus |
| `omnifocus_next` | 每个项目的下一步行动，用来在有日期的任务不多时补足简报 | OmniFocus |
| `rss` | RSS/Atom 源的最新标题 | 网络 |
| `note` | 固定文字 | 无 |

`homecenter slots` 会列出当前注册的全部类型。

### 计划中的插槽

| 插槽 | 对应需求 | 依赖 |
|---|---|---|
| `captured` | 「新收集」：上次简报后收集进来的待办 | 收集功能（F2–F4） |
| `heptabase_learning` | 「今天要学」 | Heptabase 连接器 |

## 出口

出口实现一个方法：`publish(brief, previous_ref) -> ref`，自己决定怎么渲染。返回的 `ref` 存进 SQLite，同一天再跑时传回来，出口据此替换旧内容而不是重复追加。

- `craft`：把简报写成当天每日笔记顶部的一张卡片页。页面的块 ID 就是 `ref`；重跑时删掉旧页面再建新的。
- `stdout`：打印成纯 Markdown，`--dry-run` 用它。

### 简报在 Craft 里的样子

`render.py` 里的 `render_craft_blocks` 产出 Craft 的块 JSON，用到这些 Craft 特性：

| 元素 | 用法 |
|---|---|
| 卡片页、主题、字体、封面图 | 整页的风格；封面每天从 Unsplash 换一张。都在 `[brief.sink_options]` 里配置 |
| 居中的说明文字 | 页首一行摘要：日期、星期、各节条数 |
| 彩色提示框 | 「今天先做这三件」，每条下面一行小字写理由或截止情况 |
| 彩色标签 | 任务所属的项目；同一个项目始终是同一种颜色 |
| 红色高亮 | 今天截止和已逾期 |
| 任务块 | 可勾选的任务，链接回 OmniFocus |
| 链接卡片 | `cards` 形态的节，比如新闻 |
| 分隔线 | 各节之间 |

样式失败不会影响简报内容：主题或封面设不上时，页面照常发布。

简报里的任务是真正的 Craft 任务块，链接里带 OmniFocus 任务 ID，后面的双向同步靠这个 ID 对应两边。

## 流水线

`pipeline.py` 用 LangGraph 把四步连成一张图：`collect → derive → publish → record`。现在是一条直线；选 LangGraph 是为了后面的收集流程，那里需要中途停下来等我在 Telegram 上确认，再接着跑。

## 模型在哪里用

只有 `focus` 插槽的 `mode = "llm"` 会调用模型，而且失败时自动退回按规则排序。默认配置完全不调用模型。

## 连接与鉴权

- 每个 MCP server 在配置的 `[servers.<名字>]` 下，`auth` 是 `none` 或 `oauth`。
- OAuth：运行一次 `homecenter login <名字>`，在浏览器里授权，之后令牌存在 `data/tokens/<名字>.json`（权限 600），无人值守运行时自动续期。
- 连不上的 server 不会让整次运行失败，只会让依赖它的插槽显示错误。

## 以后的扩展点

这些还没有代码，先记下打算放在哪，免得到时候改动现有结构：

- **来源（收集）**：`sources/`，每个来源一个类（Telegram、Gmail、Slack、Heptabase），产出「候选待办」，进 SQLite 的待确认队列。形态和插槽对称：注册表加配置。
- **通知**：`notifiers/`，Telegram 一个实现，负责确认、快到期提醒、晚上回顾、失败通知。
- **同步**：一条独立的流水线，定时读 Craft 简报页里的任务状态和 OmniFocus 的任务状态，按 SQLite 里上次同步的状态判断是哪边改的。

## 运行

```bash
uv sync
cp config.example.toml config.toml
export CRAFT_MCP_URL='...'            # Craft 的 MCP 链接
uv run homecenter login omnifocus     # 只需一次
uv run homecenter brief --dry-run     # 打印，不发布
uv run homecenter brief               # 发布到 Craft
uv run pytest
```
