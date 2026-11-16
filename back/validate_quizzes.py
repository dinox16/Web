from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Iterable, Optional

from back.quiz import validate_questions

DEFAULT_DIR = Path(__file__).resolve().parent.parent / "data" / "quizzes"


def _collect(targets: Iterable[str]) -> list[Path]:
    files: list[Path] = []
    for target in targets:
        path = Path(target)
        files.extend(sorted(path.glob("*.json")) if path.is_dir() else [path])
    return files


def _check(path: Path) -> list[str]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return [f"không đọc được file: {exc}"]
    return validate_questions(data)


def main(argv: Optional[list[str]] = None) -> int:
    files = _collect(argv if argv is not None else sys.argv[1:] or [str(DEFAULT_DIR)])
    failed = 0
    for path in files:
        issues = _check(path)
        for issue in issues:
            print(f"{path.name}: {issue}")
        failed += bool(issues)
    print(f"Đã kiểm tra {len(files)} file, {failed} file có lỗi.")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
