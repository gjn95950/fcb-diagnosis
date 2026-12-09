#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
FCB 成交诊断 · 六角雷达图生成器（零依赖，只输出 SVG）

用法：
  python radar.py --scores 15,12,9,9,9,6 --out radar.svg
  python radar.py --scores 15,12,9,9,9,6 --total 60 --tier 结构性重写 \
                  --title "洛邑烧·商务宴请装" --out radar.svg

  --labels  默认「决策链匹配,诉求结构,说服路径,价值锚定,记忆差异,成交动作」
  --maxes   默认「25,20,15,15,15,10」

需要 PNG 时（Windows 本地有 Edge）：
  msedge --headless=new --disable-gpu --screenshot=radar.png \
         --window-size=640,600 file:///abs/path/radar.svg
"""
import argparse
import math
import sys

W, H = 640, 600
CX, CY, R = 320, 298, 162
N = 6

BG = "#0f1f18"
GRID = "#2c4a38"
TEXT = "#e8f3ec"
DIM = "#8fa89a"
ACCENT = "#6ee7a0"
ACCENT2 = "#c6ff6e"
BAD = "#f06a5f"
WARN = "#f5b545"

DEFAULT_LABELS = ["决策链匹配", "诉求结构", "说服路径", "价值锚定", "记忆差异", "成交动作"]
DEFAULT_MAXES = [25, 20, 15, 15, 15, 10]


def axis_point(i, ratio):
    ang = math.radians(-90 + 360.0 / N * i)
    return CX + R * ratio * math.cos(ang), CY + R * ratio * math.sin(ang)


def ring(ratio):
    pts = []
    for i in range(N):
        x, y = axis_point(i, ratio)
        pts.append(f"{x:.1f},{y:.1f}")
    return " ".join(pts)


def color_for(ratio):
    if ratio >= 0.75:
        return ACCENT
    if ratio >= 0.5:
        return ACCENT2
    if ratio >= 0.35:
        return WARN
    return BAD


def build(scores, maxes, labels, total, tier, title):
    ratios = [min(max(s / m, 0.0), 1.0) for s, m in zip(scores, maxes)]

    out = []
    a = out.append
    a(f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">')
    a(f'<rect width="{W}" height="{H}" fill="{BG}"/>')

    # 细网格底纹
    a('<defs><pattern id="g" width="26" height="26" patternUnits="userSpaceOnUse">'
      f'<path d="M26 0H0V26" fill="none" stroke="{ACCENT}" stroke-opacity="0.045" stroke-width="1"/>'
      '</pattern></defs>')
    a(f'<rect width="{W}" height="{H}" fill="url(#g)"/>')

    # 标题
    if title:
        a(f'<text x="34" y="42" fill="{TEXT}" font-size="19" font-weight="700" '
          f'font-family="Microsoft YaHei,PingFang SC,sans-serif">{title}</text>')
        a(f'<text x="34" y="64" fill="{ACCENT2}" font-size="11" letter-spacing="3" '
          f'font-family="ui-monospace,monospace">FCB DIAGNOSIS</text>')

    # 网格环
    for k in range(1, 6):
        ratio = k / 5.0
        o = 0.30 if k == 5 else 0.16
        a(f'<polygon points="{ring(ratio)}" fill="none" stroke="{GRID}" '
          f'stroke-opacity="{o}" stroke-width="1"/>')

    # 轴线
    for i in range(N):
        x, y = axis_point(i, 1.0)
        a(f'<line x1="{CX}" y1="{CY}" x2="{x:.1f}" y2="{y:.1f}" '
          f'stroke="{GRID}" stroke-opacity="0.42" stroke-width="1"/>')

    # 数据面
    data_pts = []
    for i, r in enumerate(ratios):
        x, y = axis_point(i, r)
        data_pts.append(f"{x:.1f},{y:.1f}")
    a(f'<polygon points="{" ".join(data_pts)}" fill="{ACCENT}" fill-opacity="0.20" '
      f'stroke="{ACCENT}" stroke-width="2.2" stroke-linejoin="round"/>')

    # 顶点
    for i, r in enumerate(ratios):
        x, y = axis_point(i, r)
        c = color_for(r)
        a(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="4.2" fill="{c}"/>')
        a(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="8" fill="{c}" fill-opacity="0.16"/>')

    # 标签与分数
    for i, (lb, s, m, r) in enumerate(zip(labels, scores, maxes, ratios)):
        ang = math.radians(-90 + 360.0 / N * i)
        cos_v = math.cos(ang)
        x = CX + (R + 30) * cos_v
        y = CY + (R + 30) * math.sin(ang)

        if cos_v > 0.25:
            anchor, dx = "start", 0
        elif cos_v < -0.25:
            anchor, dx = "end", 0
        else:
            anchor, dx = "middle", 0

        y_shift = 0
        if abs(cos_v) <= 0.25 and math.sin(ang) < 0:
            y_shift = -10
        if abs(cos_v) <= 0.25 and math.sin(ang) > 0:
            y_shift = 16

        a(f'<text x="{x + dx:.1f}" y="{y + y_shift:.1f}" fill="{TEXT}" font-size="13" '
          f'text-anchor="{anchor}" font-family="Microsoft YaHei,PingFang SC,sans-serif">{lb}</text>')
        a(f'<text x="{x + dx:.1f}" y="{y + y_shift + 17:.1f}" fill="{color_for(r)}" '
          f'font-size="12" font-weight="700" text-anchor="{anchor}" '
          f'font-family="ui-monospace,monospace">{s}<tspan fill="{DIM}" font-weight="400">/{m}</tspan></text>')

    # 中心点
    a(f'<circle cx="{CX}" cy="{CY}" r="2.5" fill="{DIM}"/>')

    # 底部总分
    t_ratio = total / 100.0
    t_color = color_for(t_ratio)
    a('<line x1="34" y1="524" x2="606" y2="524" stroke="' + GRID + '" stroke-opacity="0.5"/>')
    a(f'<text x="34" y="566" fill="{DIM}" font-size="12" '
      f'font-family="Microsoft YaHei,PingFang SC,sans-serif">总分</text>')
    a(f'<text x="72" y="572" fill="{t_color}" font-size="34" font-weight="800" '
      f'font-family="ui-monospace,monospace">{total}<tspan fill="{DIM}" font-size="14" font-weight="400">/100</tspan></text>')
    if tier:
        a(f'<text x="606" y="568" fill="{t_color}" font-size="15" font-weight="700" '
          f'text-anchor="end" font-family="Microsoft YaHei,PingFang SC,sans-serif">{tier}</text>')

    a('</svg>')
    return "\n".join(out)


def parse_list(text, cast, n, default):
    if not text:
        return default
    parts = [p.strip() for p in text.split(",") if p.strip()]
    if len(parts) != n:
        raise ValueError(f"需要 {n} 个值，收到 {len(parts)} 个：{text}")
    return [cast(p) for p in parts]


def main():
    ap = argparse.ArgumentParser(description="生成 FCB 六角诊断雷达图（SVG）")
    ap.add_argument("--scores", required=True, help="六个维度得分，逗号分隔")
    ap.add_argument("--out", default="radar.svg", help="输出 SVG 路径")
    ap.add_argument("--labels", default=None, help="六个维度名称，逗号分隔")
    ap.add_argument("--maxes", default=None, help="六个维度满分，逗号分隔")
    ap.add_argument("--total", type=int, default=None, help="总分；不给则按得分求和")
    ap.add_argument("--tier", default="", help="档位文字，如 结构性重写")
    ap.add_argument("--title", default="", help="图标题，通常是产品或文案名")
    args = ap.parse_args()

    try:
        scores = parse_list(args.scores, int, N, None)
        maxes = parse_list(args.maxes, int, N, DEFAULT_MAXES)
        labels = parse_list(args.labels, str, N, DEFAULT_LABELS)
    except ValueError as e:
        print(f"参数错误：{e}", file=sys.stderr)
        sys.exit(1)

    if not (len(scores) == len(maxes) == len(labels) == N):
        print("维度数量必须是 6", file=sys.stderr)
        sys.exit(1)

    total = args.total if args.total is not None else sum(scores)
    svg = build(scores, maxes, labels, total, args.tier, args.title)

    with open(args.out, "w", encoding="utf-8") as f:
        f.write(svg)
    print(f"已生成：{args.out}（总分 {total}）")


if __name__ == "__main__":
    main()
