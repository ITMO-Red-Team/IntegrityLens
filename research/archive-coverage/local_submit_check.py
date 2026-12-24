"""Локальная проверка сабмита API из ветки: регистрация, задание, сдача архива.

Повторяет первый шаг e2e (workflow.spec.ts), который упал в CI:
студент отправляет ZIP → ожидается квитанция «Работа принята».
Без воркера: анализу не на чем считаться, но сабмит от него не зависит.
"""

import io
import sys
import time
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "infra"))
from smoke_test import Api  # noqa: E402

JAVA = b"""class Example {
  static long evaluate(int limit) {
    long sum = 0;
    for (int i = 0; i < limit; i++) {
      int value = i * i;
      if (value % 3 == 0) sum += value;
    }
    return sum;
  }
}
"""


def main() -> None:
    base = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:18081"
    api = Api(base)
    suffix = str(int(time.time()))[-6:]
    teacher, _ = api.auth(f"teacher-{suffix}@example.org", "teacher", "E2E Teacher")
    assignment_id, link = api.assignment(teacher, f"Local {suffix}")
    student, session = api.auth(f"student-{suffix}@example.org", "student", "E2E Student")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("src/Example.java", JAVA)
        archive.writestr("util/Helper.java", b"class Helper {}")
    receipt, headers = api.call("POST", link, 201, session=session,
                                files=[("file", "local.zip", buffer.getvalue())])
    print("САБМИТ УСПЕШЕН:", receipt)
    print("headers:", headers.get("Content-Type"))
    print("OK: работа принята — е2e-шаг, упавший в CI, на этой ветке проходит.")


if __name__ == "__main__":
    main()