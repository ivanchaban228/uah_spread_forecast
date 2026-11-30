#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Run pytest and save reports; fall back to a writable user/temp directory."""
from __future__ import annotations

import csv
import datetime as dt
import os
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def choose_report_dir() -> Path:
    candidates = [
        ROOT / "test_reports",
        Path.home() / "Documents" / "UAH_Spread_Forecast_test_reports",
        Path(tempfile.gettempdir()) / "UAH_Spread_Forecast_test_reports",
    ]
    errors = []
    for folder in candidates:
        try:
            folder.mkdir(parents=True, exist_ok=True)
            probe = folder / ".write_test"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
            return folder
        except OSError as exc:
            errors.append(f"{folder}: {exc}")
    raise PermissionError(
        "Не вдалося створити папку звітів у жодному доступному місці:\n"
        + "\n".join(errors)
    )


def main() -> int:
    print("=" * 72)
    print("UAH SPREAD FORECAST — АВТОМАТИЧНЕ ТЕСТУВАННЯ")
    print("=" * 72)
    print(f"Папка проєкту: {ROOT}")

    try:
        report_dir = choose_report_dir()
    except OSError as exc:
        print(f"ПОМИЛКА: немає доступної папки для звітів.\n{exc}")
        return 2

    xml_file = report_dir / "pytest_results.xml"
    txt_file = report_dir / "test_report.txt"
    csv_file = report_dir / "test_results.csv"
    log_file = report_dir / "pytest_full_output.txt"

    started = dt.datetime.now().astimezone()
    command = [
        sys.executable, "-m", "pytest", "-v", "--tb=short",
        f"--junitxml={xml_file}"
    ]
    print(f"Папка для звітів: {report_dir}")
    print("Команда:", " ".join(command))
    print("\nЗапуск тестів...\n")

    t0 = time.perf_counter()
    try:
        proc = subprocess.run(
            command, cwd=ROOT, text=True, encoding="utf-8",
            errors="replace", stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT
        )
    except FileNotFoundError:
        print("ПОМИЛКА: Python або pytest не знайдено.")
        return 2
    except Exception as exc:
        print(f"ПОМИЛКА запуску pytest: {exc}")
        return 2

    elapsed = time.perf_counter() - t0
    output = proc.stdout or ""
    print(output)
    log_file.write_text(output, encoding="utf-8")

    cases = []
    totals = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0}
    if xml_file.exists():
        try:
            root = ET.parse(xml_file).getroot()
            suites = [root] if root.tag == "testsuite" else list(root.iter("testsuite"))
            for suite in suites:
                for key in totals:
                    totals[key] += int(suite.attrib.get(key, 0))
                for case in suite.findall("testcase"):
                    failure = case.find("failure")
                    error = case.find("error")
                    skipped = case.find("skipped")
                    if failure is not None:
                        status = "FAILED"
                        detail = (failure.attrib.get("message", "") + "\n" + (failure.text or "")).strip()
                    elif error is not None:
                        status = "ERROR"
                        detail = (error.attrib.get("message", "") + "\n" + (error.text or "")).strip()
                    elif skipped is not None:
                        status = "SKIPPED"
                        detail = (skipped.attrib.get("message", "") + "\n" + (skipped.text or "")).strip()
                    else:
                        status, detail = "PASSED", ""
                    cases.append({
                        "test": case.attrib.get("name", ""),
                        "class": case.attrib.get("classname", ""),
                        "duration_seconds": case.attrib.get("time", ""),
                        "status": status,
                        "details": detail,
                    })
        except Exception as exc:
            print(f"\nНе вдалося розібрати XML-звіт: {exc}")

    with csv_file.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(
            f, fieldnames=["test", "class", "duration_seconds", "status", "details"]
        )
        writer.writeheader()
        writer.writerows(cases)

    passed = sum(c["status"] == "PASSED" for c in cases)
    failed = sum(c["status"] == "FAILED" for c in cases)
    errors = sum(c["status"] == "ERROR" for c in cases)
    skipped = sum(c["status"] == "SKIPPED" for c in cases)
    ended = dt.datetime.now().astimezone()

    summary = [
        "UAH SPREAD FORECAST — ЗВІТ АВТОМАТИЧНОГО ТЕСТУВАННЯ",
        "=" * 62,
        f"Початок: {started.isoformat(timespec='seconds')}",
        f"Завершення: {ended.isoformat(timespec='seconds')}",
        f"Тривалість: {elapsed:.2f} с",
        f"Каталог проєкту: {ROOT}",
        f"Каталог звітів: {report_dir}",
        "",
        f"Усього тестів: {len(cases) if cases else totals['tests']}",
        f"Успішно: {passed}",
        f"Не пройшли: {failed}",
        f"Помилки виконання: {errors}",
        f"Пропущено: {skipped}",
        f"Код завершення pytest: {proc.returncode}",
        "",
        "ДЕТАЛЬНІ РЕЗУЛЬТАТИ",
        "-" * 62,
    ]
    for c in cases:
        summary.append(
            f"[{c['status']}] {c['class']}::{c['test']} ({c['duration_seconds']} с)"
        )
        if c["details"]:
            summary.append("    " + c["details"].replace("\n", "\n    "))
    if not cases:
        summary += [
            "Не отримано деталізованих тест-кейсів. Перевірте повний журнал pytest.",
            "", output
        ]
    summary += [
        "", "ФАЙЛИ ЗВІТУ",
        f"- {txt_file.name}", f"- {csv_file.name}",
        f"- {xml_file.name}", f"- {log_file.name}"
    ]
    txt_file.write_text("\n".join(summary), encoding="utf-8")

    print("\n" + "=" * 72)
    print("ПІДСУМОК")
    print(
        f"Усього: {len(cases) if cases else totals['tests']} | "
        f"Успішно: {passed} | Не пройшли: {failed} | "
        f"Помилки: {errors} | Пропущено: {skipped}"
    )
    print(f"Звіти збережено в: {report_dir}")
    print("- test_report.txt — підсумок")
    print("- test_results.csv — таблиця результатів")
    print("- pytest_results.xml — машинозчитуваний звіт")
    print("- pytest_full_output.txt — повний журнал")
    print("=" * 72)
    return proc.returncode


if __name__ == "__main__":
    raise SystemExit(main())
