"""Excel log via openpyxl. One row per attempt."""
from __future__ import annotations
from dataclasses import dataclass, asdict
from datetime import datetime
from openpyxl import Workbook, load_workbook
from .config import LOG_XLSX, LOG_DIR

HEADERS = [
    "Date", "Platform", "Problem#", "Title", "Difficulty",
    "Tags", "Status", "Language", "Runtime", "Notes",
]


@dataclass
class LogRow:
    date: str
    platform: str
    problem_no: str
    title: str
    difficulty: str
    tags: str
    status: str      # dry-run / submitted / accepted / wrong / error
    language: str
    runtime: str
    notes: str


def _ensure() -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    if LOG_XLSX.exists():
        return
    wb = Workbook()
    ws = wb.active
    ws.title = "solutions"
    ws.append(HEADERS)
    for i, w in enumerate([12, 12, 12, 40, 10, 25, 12, 10, 10, 40], start=1):
        ws.column_dimensions[chr(64 + i)].width = w
    try:
        wb.save(LOG_XLSX)
    except PermissionError:
        pass  # fall-through — _save_with_fallback will write a sidecar


def append(row: LogRow) -> None:
    _ensure()
    _save_with_fallback(row)


def _save_with_fallback(row: LogRow) -> None:
    values = [
        row.date, row.platform, row.problem_no, row.title, row.difficulty,
        row.tags, row.status, row.language, row.runtime, row.notes,
    ]
    try:
        wb = load_workbook(LOG_XLSX)
        ws = wb["solutions"]
        ws.append(values)
        wb.save(LOG_XLSX)
        return
    except PermissionError:
        pass
    # solutions.xlsx locked (usually open in Excel). Fall back to a sidecar file.
    fallback = LOG_XLSX.with_name(
        f"solutions_{datetime.now().strftime('%Y%m%d')}.xlsx"
    )
    if fallback.exists():
        wb = load_workbook(fallback)
        ws = wb["solutions"]
    else:
        wb = Workbook()
        ws = wb.active
        ws.title = "solutions"
        ws.append(HEADERS)
    ws.append(values)
    wb.save(fallback)
    print(f"[log] main xlsx locked, wrote to {fallback.name} instead")


def now_row(platform: str, **kw) -> LogRow:
    return LogRow(
        date=datetime.now().strftime("%Y-%m-%d %H:%M"),
        platform=platform,
        problem_no=kw.get("problem_no", ""),
        title=kw.get("title", ""),
        difficulty=kw.get("difficulty", ""),
        tags=kw.get("tags", ""),
        status=kw.get("status", ""),
        language=kw.get("language", ""),
        runtime=kw.get("runtime", ""),
        notes=kw.get("notes", ""),
    )


COL = {name: i + 1 for i, name in enumerate(HEADERS)}  # 1-based


def list_pending(platform_filter: str | None = None) -> list[dict]:
    """Return rows where Status == 'dry-run', newest first (LIFO stack).
    Each dict includes _row (the sheet row number) for later updates."""
    if not LOG_XLSX.exists():
        return []
    try:
        wb = load_workbook(LOG_XLSX)
    except PermissionError:
        print("[log] can't read solutions.xlsx (open in Excel?); pending list empty")
        return []
    if "solutions" not in wb.sheetnames:
        return []
    ws = wb["solutions"]
    out = []
    for r in range(2, ws.max_row + 1):
        status = ws.cell(row=r, column=COL["Status"]).value
        if status != "dry-run":
            continue
        platform = ws.cell(row=r, column=COL["Platform"]).value
        if platform_filter and platform != platform_filter:
            continue
        out.append({
            "_row": r,
            "date": ws.cell(row=r, column=COL["Date"]).value,
            "platform": platform,
            "problem_no": str(ws.cell(row=r, column=COL["Problem#"]).value or ""),
            "title": ws.cell(row=r, column=COL["Title"]).value or "",
            "difficulty": ws.cell(row=r, column=COL["Difficulty"]).value or "",
            "tags": ws.cell(row=r, column=COL["Tags"]).value or "",
        })
    # LIFO — newest first
    out.reverse()
    return out


def mark_status(row_num: int, status: str, runtime: str = "", notes: str | None = None) -> None:
    """Update Status/Runtime/Notes on an existing row."""
    if not LOG_XLSX.exists():
        return
    try:
        wb = load_workbook(LOG_XLSX)
        ws = wb["solutions"]
        ws.cell(row=row_num, column=COL["Status"]).value = status
        if runtime:
            ws.cell(row=row_num, column=COL["Runtime"]).value = runtime
        if notes is not None:
            prev = ws.cell(row=row_num, column=COL["Notes"]).value or ""
            joined = f"{prev} | {notes}" if prev else notes
            ws.cell(row=row_num, column=COL["Notes"]).value = joined
        wb.save(LOG_XLSX)
    except PermissionError:
        print(f"[log] can't update row {row_num} — solutions.xlsx locked (close Excel)")
