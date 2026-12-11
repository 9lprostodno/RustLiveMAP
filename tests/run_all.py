"""Запуск всех тестов: python tests/run_all.py [путь к дереву с rustlive/ (по умолчанию корень репозитория)].

Тесты работают на заглушках PySide6 (tests/stubs), настоящий Qt для них не нужен.
"""
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else HERE.parent


def main():
    tests = sorted(p for p in HERE.glob("*test.py"))
    failed = []
    for t in tests:
        start = time.time()
        res = subprocess.run([sys.executable, str(t), str(ROOT)], capture_output=True, text=True)
        ok = res.returncode == 0
        print(f"{'OK  ' if ok else 'FAIL'} {t.name:<16} {time.time() - start:5.1f} с", flush=True)
        if not ok:
            failed.append(t.name)
            print(res.stdout[-4000:], res.stderr[-4000:], sep="\n")
    print(f"\nВсего: {len(tests)}, с ошибками: {len(failed)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
