"""Refresh the close chart, latest quote and first closing-price level hits."""

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from tempfile import NamedTemporaryFile


LEVEL_TRACKING_START = date(2026, 12, 10)
CLOSE_LEVELS = (Decimal("145.00"), Decimal("130.00"))


@dataclass(frozen=True)
class Quote:
    day: date
    timestamp: str
    close: Decimal
    previous: Decimal
    percent: Decimal


def block(document, name):
    start, end = f"<!-- {name} -->", f"<!-- /{name} -->"
    if document.count(start) != 1 or document.count(end) != 1:
        raise ValueError(f"文档必须包含一组 {name} 标记")
    left, right = document.index(start) + len(start), document.index(end)
    if right < left:
        raise ValueError(f"{name} 标记顺序错误")
    return left, right


def read_quotes(table):
    rows = [line.strip() for line in table.splitlines() if line.strip()]
    if len(rows) < 3 or not re.fullmatch(r"\|(?:\s*:?-{2,}:?\s*\|){5}", rows[1]):
        raise ValueError("每日收盘表缺少五列表头、分隔行或数据")
    by_day = {}
    for row in rows[2:]:
        cells = [v.strip() for v in row.strip("|").split("|")]
        if len(cells) != 5:
            raise ValueError(f"每日收盘表字段数错误：{row}")
        timestamp, close, previous, percent, sources = cells
        if not re.fullmatch(r"\d{4}-\d\d-\d\d (?:13|16):00 (?:EDT|EST)", timestamp):
            raise ValueError(f"请填写常规或提前收盘的美东时间：{timestamp}")
        day = date.fromisoformat(timestamp.split()[0])
        percent = percent.replace("−", "-")
        if not all(re.fullmatch(r"\d+(?:\.\d+)?", p) for p in (close, previous)):
            raise ValueError(f"{day} 股价格式错误")
        if not re.fullmatch(r"[+-]?\d+(?:\.\d{1,2})?%", percent) or "[" not in sources:
            raise ValueError(f"{day} 缺少有效涨跌幅或来源链接")
        quote = Quote(day, timestamp, Decimal(close), Decimal(previous), Decimal(percent[:-1]))
        if min(quote.close, quote.previous) <= 0:
            raise ValueError(f"{day} 股价必须大于零")
        computed = ((quote.close - quote.previous) / quote.previous * 100).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        if computed != quote.percent:
            raise ValueError(f"{day} 涨跌幅与前收、收盘价不符，按表中价格应为 {computed:+.2f}%")
        if day in by_day and by_day[day] != quote:
            raise ValueError(f"{day} 存在相互冲突的收盘记录")
        by_day[day] = quote
    return [by_day[day] for day in sorted(by_day)]


def render_svg(quotes):
    window = quotes[-30:]
    prices = [float(q.close) for q in window]
    low, high = min(prices), max(prices)
    padding = max((high - low) * 0.14, high * 0.003, 0.03)
    bottom, top = max(0, low - padding), high + padding
    left, right, upper, lower = 64, 610, 69, 191
    points = []
    for i, price in enumerate(prices):
        x = left + (right - left) * i / (len(prices) - 1) if len(prices) > 1 else (left + right) / 2
        y = lower - (price - bottom) / (top - bottom) * (lower - upper)
        points.append((x, y))
    path = " ".join(f"{x:.2f},{y:.2f}" for x, y in points)
    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 640 237" role="img" aria-labelledby="title desc">',
        f'<title id="title">MRVL 最近 {len(window)} 个交易日收盘价</title>',
        f'<desc id="desc">{window[0].day} 至 {window[-1].day}；最低 {low:.2f}、最高 {high:.2f} 美元。</desc>',
        '<rect width="640" height="237" rx="12" fill="#f8fafc"/>',
        '<g font-family="system-ui, sans-serif" fill="#1e293b">',
        f'<text x="20" y="32" font-size="20" font-weight="700">MRVL 收盘价 · 最近 {len(window)} 个交易日</text>',
        '<text x="20" y="54" font-size="14" fill="#475569">美元 / 股</text>',
        f'<text x="610" y="52" text-anchor="end" font-size="14">区间最低 {low:.2f}　最高 {high:.2f}</text>',
    ]
    for step in range(4):
        y = upper + (lower - upper) * step / 3
        value = top + (bottom - top) * step / 3
        parts += [
            f'<line x1="{left}" x2="{right}" y1="{y:.2f}" y2="{y:.2f}" stroke="#cbd5e1"/>',
            f'<text x="{left - 8}" y="{y + 4:.2f}" text-anchor="end" font-size="13">{value:.2f}</text>',
        ]
    parts.append(f'<polyline points="{path}" fill="none" stroke="#036d7a" stroke-width="3.2" stroke-linecap="round" stroke-linejoin="round"/>')
    for quote, (x, y) in zip(window, points):
        parts.append(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="3.7" fill="#036d7a" stroke="#fff"><title>{quote.day} · {quote.close:.2f} 美元</title></circle>')
    for i in sorted({0, len(window) - 1}):
        anchor = "middle" if len(window) == 1 else ("start" if i == 0 else "end")
        parts.append(f'<text x="{points[i][0]:.2f}" y="218" text-anchor="{anchor}" font-size="15">{window[i].day}</text>')
    return "\n".join(parts + ["</g>", "</svg>", ""])


def save_if_changed(path, data):
    if path.exists() and path.read_bytes() == data:
        return
    with NamedTemporaryFile(dir=path.parent, delete=False) as out:
        temp = Path(out.name)
        out.write(data)
    try:
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def render_levels(quotes, newline):
    # read_quotes returns one closing observation per trading date, oldest first.
    eligible = [q for q in quotes if q.day >= LEVEL_TRACKING_START]
    rows = [
        "| 观察价（USD） | 状态 | 首次达标收盘（美东） | 收盘价（USD） | 中文分析 |",
        "|---:|---|---|---:|---|",
    ]
    for level in CLOSE_LEVELS:
        first = next((q for q in eligible if q.close <= level), None)
        if first is None:
            rows.append(f"| {level:.2f} | 待首次触发 | — | — | — |")
        else:
            link = f"[首次触发分析](articles/{first.day}-close-levels.md)"
            rows.append(f"| {level:.2f} | 已触发 | {first.timestamp} | {first.close:.2f} | {link} |")
    return newline.join(rows)


def refresh(folder):
    history = folder / "price-history.md"
    document = history.read_bytes().decode("utf-8")
    data_start, data_end = block(document, "daily-closes")
    latest_block = block(document, "latest")
    levels_block = block(document, "levels")
    spans = sorted([latest_block, levels_block, (data_start, data_end)])
    if any(left[1] >= right[0] for left, right in zip(spans, spans[1:])):
        raise ValueError("行情摘要、观察档位和逐日收盘表的标记不能重叠")
    quotes = read_quotes(document[data_start:data_end])
    last = quotes[-1]
    summary = (
        f"**{last.timestamp}（美东）收盘 {last.close:.2f} 美元**，"
        f"前收 {last.previous:.2f} 美元，变动 {last.close - last.previous:+.2f} 美元（{last.percent:+.2f}%）。"
    )
    newline = "\r\n" if "\r\n" in document else "\n"
    updated = document
    sections = [(latest_block, summary), (levels_block, render_levels(quotes, newline))]
    for (start, end), content in sorted(sections, reverse=True):
        updated = updated[:start] + newline * 2 + content + newline * 2 + updated[end:]
    save_if_changed(folder / "closing-trend.svg", render_svg(quotes).encode("utf-8"))
    save_if_changed(history, updated.encode("utf-8"))


if __name__ == "__main__":
    refresh(Path(__file__).resolve().parent)
