"""检查本仓库与上游基线（官方发布 zip）是否一致。

机制目标：让“偏离上游基线”成为显式、可检测、默认失败的状态，而不是靠人自觉。

- 基线清单：packaging/upstream_baseline.json（按 LF 归一化的 SHA-256，避免 CRLF 假漂移）
- 本地改动白名单：packaging/upstream_local_patches.json（逐条 reason/approved_by/date/commit）
- 检查范围：src/、tests/、packaging/ocr_chain/，以及 packaging/formatdesk.spec、formatdesk.nsi
- 用法：
    python -B packaging/check_upstream_alignment.py            # 报告
    python -B packaging/check_upstream_alignment.py --strict   # 有未登记漂移则退出 1
    python -B packaging/check_upstream_alignment.py --json     # 机器可读
    python -B packaging/check_upstream_alignment.py --write-baseline \
        --upstream-dir <解包的官方目录> --version v0.1.4 --source-zip <zip 的 sha256>
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASELINE = Path(__file__).resolve().parent / "upstream_baseline.json"
PATCHES = Path(__file__).resolve().parent / "upstream_local_patches.json"

SCOPE_PREFIXES = ("src/", "tests/", "packaging/ocr_chain/")
SCOPE_FILES = ("packaging/formatdesk.spec", "packaging/formatdesk.nsi")

# 机制自身文件不属于“上游代码”，不参与漂移统计（否则检查器会自我报警）。
SCOPE_EXEMPT = {"tests/test_upstream_alignment.py"}


def in_scope(rel: str) -> bool:
    rel = rel.replace("\\", "/")
    if rel in SCOPE_FILES:
        return True
    return any(rel.startswith(prefix) for prefix in SCOPE_PREFIXES)


def hash_lf(path: Path) -> str:
    data = path.read_bytes().replace(b"\r\n", b"\n")
    return hashlib.sha256(data).hexdigest()


def load_json(path: Path, default):
    if not path.is_file():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def write_baseline(upstream_dir: Path, version: str, source_zip: str) -> dict:
    files: dict[str, dict] = {}
    for path in sorted(upstream_dir.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(upstream_dir).as_posix()
        if not in_scope(rel):
            continue
        files[rel] = {"sha256": hash_lf(path), "size": path.stat().st_size}
    payload = {
        "upstream_version": version,
        "source_zip_sha256": source_zip,
        "note": "sha256 按 LF 归一化计算；CRLF/LF 差异不算漂移。",
        "files": files,
    }
    BASELINE.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return payload


def check() -> dict:
    baseline = load_json(BASELINE, None)
    if not baseline:
        return {"ok": False, "error": f"缺少基线清单：{BASELINE}", "issues": []}
    allow = load_json(PATCHES, {"patches": []})
    allow_map = {}
    for entry in allow.get("patches", []):
        allow_map[(entry.get("kind"), entry.get("path"))] = entry

    expected: dict[str, dict] = baseline.get("files", {})
    issues: list[dict] = []

    for rel, meta in expected.items():
        path = ROOT / rel
        if not path.is_file():
            issues.append({"kind": "missing", "path": rel, "expected": meta.get("sha256")})
            continue
        actual = hash_lf(path)
        if actual != meta.get("sha256"):
            issues.append({"kind": "modified", "path": rel, "expected": meta.get("sha256"), "actual": actual})

    for path in ROOT.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(ROOT).as_posix()
        if rel.startswith((".git/", "build/", ".venv/")):
            continue
        if "__pycache__" in rel or rel.endswith((".pyc", ".pyo")):
            continue
        if not in_scope(rel) or rel in expected or rel in SCOPE_EXEMPT:
            continue
        issues.append({"kind": "added", "path": rel, "actual": hash_lf(path)})

    unapproved = []
    for issue in issues:
        entry = allow_map.get((issue["kind"], issue["path"]))
        if entry:
            issue["allowlisted"] = True
            missing_fields = [
                field
                for field in ("reason", "approved_by", "date", "commit")
                if not str(entry.get(field, "")).strip()
            ]
            if missing_fields:
                issue["allowlist_missing_fields"] = missing_fields
                unapproved.append(issue)
        else:
            issue["allowlisted"] = False
            unapproved.append(issue)

    return {
        "ok": not unapproved,
        "upstream_version": baseline.get("upstream_version"),
        "checked": len(expected),
        "drift": issues,
        "unapproved": unapproved,
        "allowlist_entries": len(allow_map),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--strict", action="store_true", help="有未登记/字段不全的漂移时退出 1")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    parser.add_argument("--write-baseline", action="store_true", help="用官方解包目录重新生成基线")
    parser.add_argument("--upstream-dir", default="", help="官方发布包解包目录")
    parser.add_argument("--version", default="", help="上游版本号，如 v0.1.4")
    parser.add_argument("--source-zip", default="", help="官方 zip 的 SHA-256")
    args = parser.parse_args(argv)

    if args.write_baseline:
        if not args.upstream_dir or not args.version:
            print("--write-baseline 需要 --upstream-dir 与 --version", file=sys.stderr)
            return 2
        payload = write_baseline(Path(args.upstream_dir), args.version, args.source_zip)
        print(f"已写入 {BASELINE}：{payload['upstream_version']}，{len(payload['files'])} 个文件")
        return 0

    result = check()
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"上游基线：{result.get('upstream_version')}；检查 {result.get('checked')} 个文件；"
              f"漂移 {len(result.get('drift', []))} 处，未登记/登记不全 {len(result.get('unapproved', []))} 处")
        for issue in result.get("drift", []):
            tag = "已登记" if issue.get("allowlisted") else "未登记"
            extra = ""
            if issue.get("allowlist_missing_fields"):
                extra = f"（白名单缺字段：{', '.join(issue['allowlist_missing_fields'])}）"
            print(f"  [{issue['kind']}] {issue['path']} - {tag}{extra}")
        if result.get("error"):
            print(f"错误：{result['error']}", file=sys.stderr)

    if args.strict and not result.get("ok"):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
