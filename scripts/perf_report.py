"""抽样耗时台账：解析 HANDOFF 中每轮抽样页与单页耗时，统计趋势与回归告警。

用法：python scripts/perf_report.py [--write docs/perf-history.json]

基线定义：HANDOFF 中最早记录耗时的 5 轮抽样（第 3-7 轮）的每轮平均耗时均值。
告警：本轮平均耗时 > 基线均值的 1.5 倍时标记 EXPENSIVE（时间开销膨胀）。
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HANDOFF = ROOT / "docs" / "HANDOFF.md"
LEDGER = ROOT / "docs" / "perf-history.json"

ROUND_RE = re.compile(r"第\s*(\d+)\s*轮")
PAGES_RE = re.compile(r"抽样页[^（(]*?([\d/、,]+)")
FALLBACK_PAGES_RE = re.compile(r"页\s*([\d/、,]+)")
SEED_RE = re.compile(r"seed\s*(\d+)")
TIMES_RE = re.compile(r"((?:\d+(?:\.\d+)?/)+[\d.]+)\s*s")


def parse_rounds(text: str) -> list[dict]:
    rounds: list[dict] = []
    seen: set[int] = set()
    for line in text.splitlines():
        m = ROUND_RE.search(line)
        if not m or ("抽样页" not in line and "随机抽样" not in line):
            continue
        round_no = int(m.group(1))
        if round_no in seen:
            continue
        pages_m = PAGES_RE.search(line) or FALLBACK_PAGES_RE.search(line)
        if not pages_m:
            continue
        pages = [p for p in re.split(r"[/、,]", pages_m.group(1)) if p.strip()]
        if not pages:
            continue
        times: list[float] = []
        for tm in TIMES_RE.finditer(line):
            vals = [float(v) for v in tm.group(1).split("/") if v]
            if len(vals) == len(pages):
                times = vals
                break
        if not times:
            continue
        seen.add(round_no)
        seed_m = SEED_RE.search(line)
        rounds.append(
            {
                "round": round_no,
                "seed": int(seed_m.group(1)) if seed_m else None,
                "pages": [int(p) for p in pages],
                "seconds": times,
                "avg": round(statistics.mean(times), 1),
                "median": round(statistics.median(times), 1),
                "max": round(max(times), 1),
            }
        )
    rounds.sort(key=lambda r: r["round"])
    return rounds


def build_report(rounds: list[dict]) -> dict:
    baseline_rounds = rounds[:5]
    baseline_avg = round(statistics.mean(r["avg"] for r in baseline_rounds), 1)
    for r in rounds:
        r["vs_baseline"] = round(r["avg"] / baseline_avg, 2)
        r["flag"] = "EXPENSIVE" if r["avg"] > baseline_avg * 1.5 else "ok"
    recent = rounds[-5:]
    recent_avg = round(statistics.mean(r["avg"] for r in recent), 1) if recent else 0.0
    return {
        "baseline_rounds": [r["round"] for r in baseline_rounds],
        "baseline_avg": baseline_avg,
        "recent_rounds": [r["round"] for r in recent],
        "recent_avg": recent_avg,
        "recent_vs_baseline": round(recent_avg / baseline_avg, 2) if baseline_avg else 0.0,
        "expensive_rounds": [r["round"] for r in rounds if r["flag"] == "EXPENSIVE"],
        "rounds": rounds,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", default=str(LEDGER))
    ap.add_argument("--round", type=int, default=0, help="本轮轮次（配合 --sample-dir 使用）")
    ap.add_argument("--sample-dir", default="", help="本轮 sample_audit 输出目录（读 index.json）")
    args = ap.parse_args()
    rounds = parse_rounds(HANDOFF.read_text(encoding="utf-8"))
    if args.round and args.sample_dir:
        index_file = Path(args.sample_dir) / "index.json"
        index = json.loads(index_file.read_text(encoding="utf-8"))
        seconds = [float(item["seconds"]) for item in index["items"]]
        current = {
            "round": args.round,
            "seed": int(index.get("seed") or 0),
            "pages": [int(p) for p in index["pages"]],
            "seconds": seconds,
            "avg": round(statistics.mean(seconds), 1),
            "median": round(statistics.median(seconds), 1),
            "max": round(max(seconds), 1),
        }
        rounds = [r for r in rounds if r["round"] != args.round] + [current]
        rounds.sort(key=lambda r: r["round"])
    report = build_report(rounds)
    out = Path(args.write)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"baseline(rounds {report['baseline_rounds']}): {report['baseline_avg']} s/page")
    print(f"recent(rounds {report['recent_rounds']}): {report['recent_avg']} s/page "
          f"({report['recent_vs_baseline']}x baseline)")
    print(f"parsed rounds: {len(rounds)}; expensive: {report['expensive_rounds']}")
    for r in rounds[-8:]:
        print(f"  round {r['round']:>2}: pages={len(r['pages'])} avg={r['avg']}s "
              f"median={r['median']}s max={r['max']}s vs={r['vs_baseline']}x {r['flag']}")
    print(f"ledger: {out}")
    if report["recent_vs_baseline"] > 1.5:
        print(f"WARNING: recent avg {report['recent_avg']} s/page is "
              f"{report['recent_vs_baseline']}x baseline {report['baseline_avg']} s/page")
        raise SystemExit(2)


if __name__ == "__main__":
    main()
