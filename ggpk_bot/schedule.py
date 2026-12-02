import argparse
import re
import subprocess
from dataclasses import dataclass
from datetime import date, datetime
from html.parser import HTMLParser
from pathlib import Path


@dataclass(frozen=True)
class Lesson:
    number: int
    periods: tuple[str, ...]
    subject: str
    teacher: str = ""
    room: str = ""


@dataclass(frozen=True)
class Cell:
    lines: tuple[str, ...]
    rowspan: int
    colspan: int

    @property
    def text(self) -> str:
        return " ".join(self.lines)


class ScheduleHTMLParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.tables: list[list[list[Cell]]] = []
        self.in_table = False
        self.cell_parts: list[str] | None = None

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self.tables.append([])
            self.in_table = True
        elif tag == "tr" and self.in_table:
            self.tables[-1].append([])
        elif tag in {"td", "th"} and self.in_table:
            attributes = dict(attrs)
            self.rowspan = int(attributes.get("rowspan") or 1)
            self.colspan = int(attributes.get("colspan") or 1)
            self.cell_parts = []
        elif tag == "br" and self.cell_parts is not None:
            self.cell_parts.append("\n")

    def handle_data(self, data):
        if self.cell_parts is not None:
            self.cell_parts.append(data.replace("\n", " "))

    def handle_endtag(self, tag):
        if tag in {"td", "th"} and self.cell_parts is not None:
            lines = [" ".join(line.split()) for line in "".join(self.cell_parts).split("\n")]
            cell = Cell(tuple(filter(None, lines)), self.rowspan, self.colspan)
            self.tables[-1][-1].append(cell)
            self.cell_parts = None
        elif tag == "table":
            self.in_table = False


def table_grid(rows: list[list[Cell]]) -> dict[tuple[int, int], Cell | None]:
    grid: dict[tuple[int, int], Cell | None] = {}
    for row_index, row in enumerate(rows):
        column = 0
        for cell in row:
            while (row_index, column) in grid:
                column += 1
            for row_offset in range(cell.rowspan):
                for column_offset in range(cell.colspan):
                    grid[row_index + row_offset, column + column_offset] = None
            # Keep the value only where the cell starts. A teacher cell spanning
            # the room row must not be read again as a room.
            grid[row_index, column] = cell
            column += cell.colspan
    return grid


def parse_schedule(html: str, group: str) -> dict[date, list[Lesson]]:
    parser = ScheduleHTMLParser()
    parser.feed(html)
    parser.close()
    group_name = group.strip().casefold()
    schedule: dict[date, list[Lesson]] = {}
    for rows in parser.tables:
        if len(rows) < 2 or not rows[1]:
            continue
        grid = table_grid(rows)
        group_column = next(
            (
                column for (row, column), cell in grid.items()
                if row == 0 and cell and cell.text.casefold() == group_name
            ),
            None,
        )
        if group_column is None:
            continue
        date_match = re.search(r"\b\d{2}\.\d{2}\.\d{4}\b", rows[1][0].text)
        if date_match is None:
            continue
        day = datetime.strptime(date_match.group(), "%d.%m.%Y").date()
        lessons = schedule.setdefault(day, [])
        for row in range(2, len(rows)):
            number = grid.get((row, 0))
            if number is None or not number.text.isdecimal():
                continue
            subject = grid.get((row, group_column))
            periods = grid.get((row, 1))
            if subject is None or not subject.text or periods is None:
                continue
            teacher = grid.get((row + 1, group_column)) if number.rowspan >= 2 else None
            room = grid.get((row + 2, group_column)) if number.rowspan >= 3 else None
            lessons.append(Lesson(
                number=int(number.text),
                periods=periods.lines,
                subject=subject.text,
                teacher=teacher.text if teacher else "",
                room=room.text if room else "",
            ))
    if not schedule:
        raise ValueError(f"В HTML нет расписания для группы {group}.")
    return schedule


def load_schedule_html(source: str) -> str:
    if not source.startswith(("http://", "https://")):
        return Path(source).read_text(encoding="windows-1251")

    command = [
        "curl", "--fail", "--silent", "--show-error", "--location",
        "--max-time", "15", "--max-redirs", "5", "--", source,
    ]
    try:
        result = subprocess.run(command, capture_output=True, check=True)
    except FileNotFoundError as error:
        raise OSError("Для загрузки по ссылке нужен curl.") from error
    except subprocess.CalledProcessError as error:
        details = error.stderr.decode(errors="replace").strip()
        raise OSError(details or f"curl завершился с кодом {error.returncode}.") from error
    return result.stdout.decode("windows-1251")


def main() -> None:
    cli = argparse.ArgumentParser(description="Показать расписание группы с сайта или из HTML-файла.")
    cli.add_argument("source", help="Ссылка на страницу или путь к HTML-файлу расписания")
    cli.add_argument("group", help="Например, ПЗТ-47")
    cli.add_argument("--date", type=date.fromisoformat, help="Дата в формате YYYY-MM-DD")
    args = cli.parse_args()

    try:
        html = load_schedule_html(args.source)
    except (OSError, ValueError) as error:
        cli.error(f"Не удалось загрузить расписание. {error}")

    try:
        schedule = parse_schedule(html, args.group)
    except ValueError as error:
        cli.error(str(error))

    if args.date is not None and args.date not in schedule:
        cli.error(f"В HTML нет таблицы на {args.date:%d.%m.%Y} для этой группы.")

    days = [args.date] if args.date is not None else sorted(schedule)
    for day in days:
        print(f"{day:%d.%m.%Y} — {args.group}")
        if not schedule[day]:
            print("  Пар нет")
        for lesson in schedule[day]:
            details = " | ".join(filter(None, (lesson.teacher, lesson.room)))
            print(f"  {lesson.number}. {', '.join(lesson.periods)} — {lesson.subject}"
                  + (f" ({details})" if details else ""))


if __name__ == "__main__":
    main()
