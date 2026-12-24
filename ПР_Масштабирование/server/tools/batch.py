"""Готовая программа: отправить пакет снимков и следить за его ходом (Т3.Б2.3; Т3.Б2.4, З2 и замеры).

Запуск из папки server (система уже работает):
    python tools/batch.py data/batch_500                 все снимки папки, поездка 1
    python tools/batch.py data/batch_20 --trip 3         другая поездка
    python tools/batch.py data/batch_500 --limit 100     первые 100 снимков

Программа собирает снимки папки в архив ZIP, отправляет POST /api/batches?trip_id=… и раз в полсекунды
спрашивает GET /api/batches/{id}, пока все задачи не завершатся. В конце печатает, за сколько секунд пакет
принят (ответ 202) и за сколько распознан: это число – в таблицу замеров.
"""

import argparse
import io
import pathlib
import sys
import time
import zipfile

import httpx


def make_archive(folder: pathlib.Path, limit: int | None = None) -> tuple[bytes, int]:
    files = sorted(p for p in folder.iterdir() if p.suffix.lower() in (".png", ".jpg", ".jpeg"))[:limit]
    if not files:
        sys.exit(f"в папке {folder} нет снимков PNG или JPEG")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_STORED) as archive:   # PNG уже сжат: без повторного сжатия
        for path in files:
            archive.write(path, path.name)
    return buffer.getvalue(), len(files)


def sec(value: float) -> str:
    return f"{value:.1f} с".replace(".", ",")


def main() -> None:
    parser = argparse.ArgumentParser(description="Отправить пакет снимков и дождаться распознавания")
    parser.add_argument("folder", type=pathlib.Path, help="папка со снимками, например data/batch_500")
    parser.add_argument("--trip", type=int, default=1, help="номер поездки (по умолчанию 1)")
    parser.add_argument("--limit", type=int, default=None, help="сколько первых снимков отправить")
    parser.add_argument("--url", default="http://127.0.0.1:8000", help="адрес шлюза")
    args = parser.parse_args()

    data, count = make_archive(args.folder, args.limit)
    with httpx.Client(base_url=args.url, timeout=30, trust_env=False) as api:
        started = time.perf_counter()
        answer = api.post("/api/batches", params={"trip_id": args.trip}, content=data,
                          headers={"Content-Type": "application/zip"})
        accepted = time.perf_counter() - started
        if answer.status_code != 202:
            sys.exit(f"пакет не принят: {answer.status_code} {answer.text[:300]}")
        batch = answer.json()
        print(f"пакет {batch['batch_id']}: {count} снимков принято за {sec(accepted)}, "
              f"адрес хода {batch['status_url']}")
        last = None
        while True:
            status = api.get(batch["status_url"]).json()
            line = (f"  {status['progress']:3d} %  готово {status['done']}, с ошибкой {status['failed']} "
                    f"из {status['total']}")
            if line != last:
                print(f"{sec(time.perf_counter() - started):>8}{line}")
                last = line
            if status["status"] == "done":
                break
            time.sleep(0.5)
    total = time.perf_counter() - started
    speed = f"{count / total:.1f}".replace(".", ",")
    print(f"пакет распознан за {sec(total)}: {speed} снимка в секунду")


if __name__ == "__main__":
    main()
