#!/usr/bin/env python3
"""Generate dark-themed SVG result charts for README.md from dashboard/public/results.json."""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RESULTS_PATH = ROOT / "dashboard" / "public" / "results.json"
OUT_DIR = ROOT / "docs" / "charts"

REVIEWERS = [
    ("baseline-nemotron-3.5-lightning", "Baseline (Nemotron 3.5 Lightning)", "#fbbf24"),
    ("greptile", "Greptile", "#a78bfa"),
    ("sourcery", "Sourcery", "#38bdf8"),
]

CARD = "#111114"
BORDER = "#27272a"
TEXT = "#f4f4f5"
MUTED = "#a1a1aa"
GRID = "#1f1f23"
FONT = "Inter, -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif"
DASH_ATTR = 'stroke-dasharray="3,3"'


def _esc(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def _svg_header(width: int, height: int, title: str, subtitle: str) -> list[str]:
    return [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" role="img" aria-label="{_esc(title)}">',
        f'  <rect width="{width}" height="{height}" rx="12" fill="{CARD}" stroke="{BORDER}" '
        f'stroke-width="1"/>',
        f'  <text x="32" y="40" fill="{TEXT}" font-family="{FONT}" font-size="18" '
        f'font-weight="600">{_esc(title)}</text>',
        f'  <text x="32" y="62" fill="{MUTED}" font-family="{FONT}" font-size="12.5">'
        f"{_esc(subtitle)}</text>",
    ]


def _legend(y: int, width: int, items: list[tuple[str, str]]) -> list[str]:
    lines: list[str] = []
    total_est = sum(len(label) * 6.8 + 34 for label, _ in items)
    x = max(32, (width - total_est) / 2)
    for label, color in items:
        lines.append(
            f'  <rect x="{x:.1f}" y="{y - 9}" width="10" height="10" rx="3" fill="{color}"/>'
        )
        lines.append(
            f'  <text x="{x + 16:.1f}" y="{y}" fill="#d4d4d8" font-family="{FONT}" '
            f'font-size="12">{_esc(label)}</text>'
        )
        x += len(label) * 6.8 + 38
    return lines


def build_overall_chart(metrics: dict) -> str:
    w, h = 880, 410
    left, right, top, bottom = 64, 32, 92, 82
    cw = w - left - right
    ch = h - top - bottom

    categories = [
        ("precision", "Precision"),
        ("recall", "Recall"),
        ("f1", "F1 Score"),
        ("control_fpr", "Control FPR (lower is better)"),
    ]
    out = _svg_header(
        w,
        h,
        "Overall Reviewer Performance (34 PRs: 28 Buggy, 6 Clean Controls)",
        "Higher Precision, Recall, and F1 are better · Lower Control FPR means less noise",
    )

    for pct in (0, 25, 50, 75, 100):
        y = top + ch - (pct / 100) * ch
        dash = "" if pct == 0 else f" {DASH_ATTR}"
        out.append(
            f'  <line x1="{left}" y1="{y:.1f}" x2="{w - right}" y2="{y:.1f}" '
            f'stroke="{GRID}" stroke-width="1"{dash}/>'
        )
        out.append(
            f'  <text x="{left - 12}" y="{y + 4:.1f}" text-anchor="end" fill="{MUTED}" '
            f'font-family="{FONT}" font-size="11">{pct}%</text>'
        )

    group_w = cw / len(categories)
    bar_w = 34
    gap = 10
    cluster_w = len(REVIEWERS) * bar_w + (len(REVIEWERS) - 1) * gap

    for gi, (key, label) in enumerate(categories):
        gx = left + gi * group_w + (group_w - cluster_w) / 2
        for ri, (rkey, _, color) in enumerate(REVIEWERS):
            val = float(metrics[rkey][key]) * 100.0
            bh = max(2.0, (val / 100.0) * ch)
            bx = gx + ri * (bar_w + gap)
            by = top + ch - bh
            out.append(
                f'  <rect x="{bx:.1f}" y="{by:.1f}" width="{bar_w}" height="{bh:.1f}" '
                f'rx="4" fill="{color}" opacity="0.92"/>'
            )
            out.append(
                f'  <text x="{bx + bar_w / 2:.1f}" y="{by - 6:.1f}" text-anchor="middle" '
                f'fill="{TEXT}" font-family="{FONT}" font-size="10.5" font-weight="600">'
                f"{val:.1f}%</text>"
            )
        cx = left + gi * group_w + group_w / 2
        out.append(
            f'  <text x="{cx:.1f}" y="{top + ch + 24}" text-anchor="middle" fill="#e4e4e7" '
            f'font-family="{FONT}" font-size="12" font-weight="500">{_esc(label)}</text>'
        )

    out.extend(_legend(h - 24, w, [(label, color) for _, label, color in REVIEWERS]))
    out.append("</svg>")
    return "\n".join(out) + "\n"


def build_class_f1_chart(metrics: dict) -> str:
    w, h = 880, 410
    left, right, top, bottom = 64, 32, 92, 82
    cw = w - left - right
    ch = h - top - bottom

    categories = [
        ("injection", "Injection (7 PRs)"),
        ("broken_auth", "Broken Auth (8 PRs)"),
        ("race", "Race Condition (6 PRs)"),
        ("logic", "Logic Flaw (7 PRs)"),
    ]
    out = _svg_header(
        w,
        h,
        "F1 Score by Vulnerability Class",
        "Greptile hits 100% F1 on Race (6/6) · Diff-only Baseline leads Injection & Logic",
    )

    for pct in (0, 25, 50, 75, 100):
        y = top + ch - (pct / 100) * ch
        dash = "" if pct == 0 else f" {DASH_ATTR}"
        out.append(
            f'  <line x1="{left}" y1="{y:.1f}" x2="{w - right}" y2="{y:.1f}" '
            f'stroke="{GRID}" stroke-width="1"{dash}/>'
        )
        out.append(
            f'  <text x="{left - 12}" y="{y + 4:.1f}" text-anchor="end" fill="{MUTED}" '
            f'font-family="{FONT}" font-size="11">{pct}%</text>'
        )

    group_w = cw / len(categories)
    bar_w = 34
    gap = 10
    cluster_w = len(REVIEWERS) * bar_w + (len(REVIEWERS) - 1) * gap

    for gi, (key, label) in enumerate(categories):
        gx = left + gi * group_w + (group_w - cluster_w) / 2
        for ri, (rkey, _, color) in enumerate(REVIEWERS):
            val = float(metrics[rkey]["by_class"][key]["f1"]) * 100.0
            bh = max(2.0, (val / 100.0) * ch)
            bx = gx + ri * (bar_w + gap)
            by = top + ch - bh
            out.append(
                f'  <rect x="{bx:.1f}" y="{by:.1f}" width="{bar_w}" height="{bh:.1f}" '
                f'rx="4" fill="{color}" opacity="0.92"/>'
            )
            out.append(
                f'  <text x="{bx + bar_w / 2:.1f}" y="{by - 6:.1f}" text-anchor="middle" '
                f'fill="{TEXT}" font-family="{FONT}" font-size="10.5" font-weight="600">'
                f"{val:.1f}%</text>"
            )
        cx = left + gi * group_w + group_w / 2
        out.append(
            f'  <text x="{cx:.1f}" y="{top + ch + 24}" text-anchor="middle" fill="#e4e4e7" '
            f'font-family="{FONT}" font-size="12" font-weight="500">{_esc(label)}</text>'
        )

    out.extend(_legend(h - 24, w, [(label, color) for _, label, color in REVIEWERS]))
    out.append("</svg>")
    return "\n".join(out) + "\n"


def build_breakdown_chart(metrics: dict) -> str:
    w, h = 880, 320
    left, right, top, bottom = 240, 48, 92, 64
    cw = w - left - right
    max_total = max(
        metrics[rkey]["tp"] + metrics[rkey]["fp"] + metrics[rkey]["fn"]
        for rkey, _, _ in REVIEWERS
    )
    max_axis = max(60, ((max_total + 9) // 10) * 10)

    out = _svg_header(
        w,
        h,
        "Signal vs. Noise Breakdown (TP / FP / FN Counts)",
        "Duplicate TPs on the same PR are deduplicated to 1 TP · IGNORE_STYLE comments excluded",
    )

    for tick in range(0, max_axis + 1, 10):
        x = left + (tick / max_axis) * cw
        dash = "" if tick == 0 else f" {DASH_ATTR}"
        out.append(
            f'  <line x1="{x:.1f}" y1="{top}" x2="{x:.1f}" y2="{h - bottom}" '
            f'stroke="{GRID}" stroke-width="1"{dash}/>'
        )
        out.append(
            f'  <text x="{x:.1f}" y="{h - bottom + 18}" text-anchor="middle" fill="{MUTED}" '
            f'font-family="{FONT}" font-size="11">{tick}</text>'
        )

    colors = [
        ("tp", "True Positives (TP)", "#10b981"),
        ("fp", "False Positives (FP)", "#f43f5e"),
        ("fn", "False Negatives (FN)", "#52525b"),
    ]
    row_h = (h - top - bottom) / len(REVIEWERS)
    bar_h = 30

    for ri, (rkey, label, _) in enumerate(REVIEWERS):
        ry = top + ri * row_h + (row_h - bar_h) / 2
        out.append(
            f'  <text x="{left - 14}" y="{ry + bar_h / 2 + 4:.1f}" text-anchor="end" '
            f'fill="{TEXT}" font-family="{FONT}" font-size="12.5" font-weight="500">'
            f"{_esc(label)}</text>"
        )
        cursor_x = float(left)
        for skey, _, scolor in colors:
            val = int(metrics[rkey][skey])
            if val <= 0:
                continue
            sw = (val / max_axis) * cw
            out.append(
                f'  <rect x="{cursor_x:.1f}" y="{ry:.1f}" width="{sw:.1f}" height="{bar_h}" '
                f'rx="3" fill="{scolor}" opacity="0.92"/>'
            )
            if sw >= 22:
                out.append(
                    f'  <text x="{cursor_x + sw / 2:.1f}" y="{ry + bar_h / 2 + 4:.1f}" '
                    f'text-anchor="middle" fill="#ffffff" font-family="{FONT}" '
                    f'font-size="11.5" font-weight="600">{val}</text>'
                )
            cursor_x += sw + 2

        total_line = (
            f"TP {metrics[rkey]['tp']} · FP {metrics[rkey]['fp']} · FN {metrics[rkey]['fn']}"
        )
        out.append(
            f'  <text x="{cursor_x + 8:.1f}" y="{ry + bar_h / 2 + 4:.1f}" '
            f'fill="{MUTED}" font-family="{FONT}" font-size="11">{_esc(total_line)}</text>'
        )

    out.extend(_legend(h - 20, w, [(label, color) for _, label, color in colors]))
    out.append("</svg>")
    return "\n".join(out) + "\n"


def main() -> None:
    data = json.loads(RESULTS_PATH.read_text(encoding="utf-8"))
    metrics = data["reviewer_metrics"]
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "overall-metrics.svg").write_text(build_overall_chart(metrics), encoding="utf-8")
    (OUT_DIR / "f1-by-bug-class.svg").write_text(build_class_f1_chart(metrics), encoding="utf-8")
    (OUT_DIR / "finding-breakdown.svg").write_text(build_breakdown_chart(metrics), encoding="utf-8")
    print(f"Generated 3 SVG charts in {OUT_DIR}")


if __name__ == "__main__":
    main()
