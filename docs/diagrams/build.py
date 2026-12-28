"""Draws the architecture diagrams as SVG. Run `python build.py`, then render to PNG
(see render.cjs). Sized for a phone: 760 px wide, text 20 px and up."""

from pathlib import Path

FONT = "'PingFang SC','Noto Sans CJK SC','WenQuanYi Zen Hei',sans-serif"
INK, MUTED, LINE, PAPER = "#1F2937", "#6B7280", "#9CA3AF", "#FFFFFF"
ORANGE, ORANGE_BG = "#D97706", "#FEF3C7"   # dispatch
TEAL, TEAL_BG = "#0F766E", "#CCFBF1"       # sync
SLATE, SLATE_BG = "#334155", "#E2E8F0"     # ledger
BLUE_BG, VIOLET_BG = "#DBEAFE", "#EDE9FE"  # apps


class Svg:
    def __init__(self, w, h):
        self.w, self.h, self.parts = w, h, []

    def rect(self, x, y, w, h, fill, stroke="none", r=16, dash=None, sw=2):
        d = f' stroke-dasharray="{dash}"' if dash else ""
        self.parts.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{r}" fill="{fill}" '
                          f'stroke="{stroke}" stroke-width="{sw}"{d}/>')

    def text(self, x, y, s, size=20, fill=INK, weight=400, anchor="start"):
        self.parts.append(f'<text x="{x}" y="{y}" font-size="{size}" fill="{fill}" font-weight="{weight}" '
                          f'text-anchor="{anchor}">{s}</text>')

    def arrow(self, points, color=LINE, both=False, dash=None, sw=3):
        path = "M" + " L".join(f"{x},{y}" for x, y in points)
        d = f' stroke-dasharray="{dash}"' if dash else ""
        start = f' marker-start="url(#s{color[1:]})"' if both else ""
        self.parts.append(f'<path d="{path}" fill="none" stroke="{color}" stroke-width="{sw}" '
                          f'stroke-linejoin="round" marker-end="url(#e{color[1:]})"{start}{d}/>')

    def circle(self, x, y, r, fill):
        self.parts.append(f'<circle cx="{x}" cy="{y}" r="{r}" fill="{fill}"/>')

    def step(self, x, y, n, label, color):
        self.circle(x + 14, y - 7, 14, color)
        self.text(x + 14, y, str(n), 18, PAPER, 700, "middle")
        self.text(x + 40, y, label, 21)

    def save(self, name):
        markers = "".join(
            f'<marker id="e{c[1:]}" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" '
            f'orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="{c}"/></marker>'
            f'<marker id="s{c[1:]}" viewBox="0 0 10 10" refX="2" refY="5" markerWidth="7" markerHeight="7" '
            f'orient="auto"><path d="M10,0 L0,5 L10,10 z" fill="{c}"/></marker>'
            for c in (LINE, ORANGE, TEAL, SLATE))
        Path(name).write_text(
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{self.w}" height="{self.h}" '
            f'viewBox="0 0 {self.w} {self.h}" font-family="{FONT}"><defs>{markers}</defs>'
            f'<rect width="{self.w}" height="{self.h}" rx="24" fill="{PAPER}"/>' + "".join(self.parts) + "</svg>",
            encoding="utf-8")


def overview():
    s = Svg(760, 640)
    # what comes in
    s.rect(40, 30, 270, 56, "#F3F4F6", r=28)
    s.text(175, 66, "进来一件事", 22, INK, 700, "middle")
    s.arrow([(175, 86), (175, 122)], ORANGE)
    # dispatch
    s.rect(40, 126, 270, 214, ORANGE_BG, ORANGE)
    s.text(62, 164, "分发", 26, ORANGE, 700)
    for n, label in enumerate(["认出是哪种事", "按规则准备动作", "问我一次", "各 app 各建一条"], 1):
        s.step(62, 168 + n * 38, n, label, ORANGE)
    # sync
    s.rect(40, 396, 270, 214, TEAL_BG, TEAL)
    s.text(62, 434, "同步", 26, TEAL, 700)
    s.text(124, 434, "每几分钟一次", 18, TEAL)
    for n, label in enumerate(["看各处现在的状态", "和账上的比", "把变化写到别处", "都一致了才记账"], 1):
        s.step(62, 438 + n * 38, n, label, TEAL)
    # apps
    s.rect(540, 96, 190, 448, "#F9FAFB", "#E5E7EB", r=20)
    s.text(635, 132, "各个 app", 20, MUTED, 700, "middle")
    s.rect(560, 150, 150, 64, VIOLET_BG, r=14)
    s.text(635, 190, "OmniFocus", 21, INK, 700, "middle")
    s.rect(560, 234, 150, 64, BLUE_BG, r=14)
    s.text(635, 274, "Craft", 21, INK, 700, "middle")
    s.rect(560, 318, 150, 64, PAPER, LINE, r=14, dash="7 6")
    s.text(635, 358, "记账 app …", 20, MUTED, 400, "middle")
    s.rect(560, 402, 150, 64, PAPER, LINE, r=14, dash="7 6")
    s.text(635, 442, "以后接的", 20, MUTED, 400, "middle")
    s.text(635, 512, "接一个 = 写一个", 17, MUTED, 400, "middle")
    s.text(635, 534, "适配器", 17, MUTED, 400, "middle")
    # ledger
    s.rect(350, 290, 150, 156, SLATE, r=18)
    s.text(425, 336, "账", 30, PAPER, 700, "middle")
    s.text(425, 372, "这几条是", 19, "#E2E8F0", 400, "middle")
    s.text(425, 398, "同一件事", 19, "#E2E8F0", 400, "middle")
    s.text(425, 428, "+ 上次的状态", 16, "#94A3B8", 400, "middle")
    # arrows
    s.arrow([(310, 180), (536, 180)], ORANGE)
    s.text(423, 168, "创建", 19, ORANGE, 700, "middle")
    s.arrow([(310, 300), (346, 318)], ORANGE)
    s.text(425, 274, "记关联", 18, ORANGE, 700, "middle")
    s.arrow([(312, 436), (346, 418)], TEAL, both=True)
    s.text(425, 476, "对账", 18, TEAL, 700, "middle")
    s.arrow([(310, 572), (635, 572), (635, 548)], TEAL, both=True)
    s.text(470, 600, "读状态 · 写状态", 19, TEAL, 700, "middle")
    s.save("overview.svg")


def dispatch():
    s = Svg(760, 700)
    s.text(40, 52, "例：一张电费账单", 24, INK, 700)
    # incoming
    s.rect(40, 76, 680, 70, "#F3F4F6", r=18)
    s.text(64, 119, "✉  BC Hydro：本期电费 $86，请在 12 月 28 日前支付", 21)
    s.arrow([(380, 146), (380, 186)], ORANGE)
    s.text(400, 174, "认出是哪种事（唯一用到模型的一步）", 17, MUTED)
    # recognised
    s.rect(40, 190, 680, 104, ORANGE_BG, ORANGE)
    s.text(64, 228, "种类", 18, ORANGE, 700)
    s.text(64, 266, "账单", 26, ORANGE, 700)
    for n, (k, v) in enumerate([("收款方", "电费"), ("金额", "86"), ("截止", "12/28")]):
        x = 220 + n * 168
        s.rect(x, 208, 150, 68, PAPER, r=12)
        s.text(x + 16, 234, k, 16, MUTED)
        s.text(x + 16, 264, v, 23, INK, 700)
    s.arrow([(380, 294), (380, 334)], ORANGE)
    s.text(400, 322, "按「账单」的规则准备动作", 17, MUTED)
    # confirm
    s.rect(110, 338, 540, 92, PAPER, ORANGE, r=22)
    s.text(134, 376, "电费 $86，12/28 截止", 21, INK, 700)
    s.text(134, 408, "建任务 + 记一笔支出？", 20)
    s.rect(548, 362, 80, 44, ORANGE, r=22)
    s.text(588, 392, "好", 21, PAPER, 700, "middle")
    s.text(380, 458, "只问一次", 17, MUTED, 400, "middle")
    s.arrow([(260, 430), (200, 492)], ORANGE)
    s.arrow([(500, 430), (560, 492)], ORANGE)
    # two apps
    s.rect(40, 496, 320, 96, VIOLET_BG, r=16)
    s.text(60, 530, "OmniFocus", 17, MUTED, 700)
    s.text(60, 568, "☐  付电费 · 截止 12/28", 22, INK, 700)
    s.rect(400, 496, 320, 96, "#F9FAFB", LINE, r=16, dash="7 6")
    s.text(420, 530, "记账 app（例子，还没接）", 17, MUTED, 700)
    s.text(420, 568, "电费  −86 · 12/28", 22, INK, 700)
    # ledger
    s.arrow([(200, 592), (200, 628)], SLATE)
    s.arrow([(560, 592), (560, 628)], SLATE)
    s.rect(40, 632, 680, 48, SLATE, r=14)
    s.text(380, 664, "账：这两条是同一件事，来自那封邮件", 20, PAPER, 700, "middle")
    s.save("dispatch.svg")


def heartbeat():
    s = Svg(760, 600)
    s.text(40, 52, "心跳：每几分钟做一遍这四步", 24, INK, 700)
    steps = [("看", "各 app 现在", "的状态"), ("比", "和账上记的", "上次状态"), ("传", "把变化写到", "别的 app"), ("记", "都一致了", "才记账")]
    for n, (head, a, b) in enumerate(steps):
        x = 40 + n * 176
        s.rect(x, 80, 152, 150, TEAL_BG, TEAL)
        s.circle(x + 76, 122, 26, TEAL)
        s.text(x + 76, 131, head, 26, PAPER, 700, "middle")
        s.text(x + 76, 178, a, 18, INK, 400, "middle")
        s.text(x + 76, 204, b, 18, INK, 400, "middle")
        if n < 3:
            s.arrow([(x + 154, 155), (x + 174, 155)], TEAL)
    s.arrow([(644, 232), (644, 262), (116, 262), (116, 234)], TEAL, dash="6 6")
    s.text(380, 288, "不调用模型，不花钱", 18, TEAL, 700, "middle")
    # example
    s.text(40, 346, "例：在 OmniFocus 里勾掉「付电费」", 22, INK, 700)
    s.rect(40, 368, 280, 84, VIOLET_BG, r=16)
    s.text(60, 400, "OmniFocus", 17, MUTED, 700)
    s.text(60, 434, "☑  付电费", 23, INK, 700)
    s.arrow([(326, 416), (434, 416)], TEAL)
    s.text(380, 400, "下一次心跳", 16, TEAL, 700, "middle")
    s.rect(440, 368, 280, 84, BLUE_BG, r=16)
    s.text(460, 400, "Craft 简报", 17, MUTED, 700)
    s.text(460, 434, "☑  付电费", 23, INK, 700)
    s.text(380, 482, "反过来也一样；两边同时改了，以 OmniFocus 为准", 18, MUTED, 400, "middle")
    # guarantee
    s.rect(40, 506, 680, 70, "#FEF2F2", "#FCA5A5", r=16)
    s.text(64, 536, "写失败了怎么办", 19, "#B91C1C", 700)
    s.text(64, 562, "账不更新，下一次心跳还会看到同一个变化，再传一次", 18)
    s.save("heartbeat.svg")


if __name__ == "__main__":
    overview(), dispatch(), heartbeat()
