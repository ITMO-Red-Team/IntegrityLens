import { unzipSync } from "fflate";

import {
  http,
  HttpResponse,
} from "msw";

import type {
  SubmissionForm,
} from "../api/target/students";

import {
  MAX_ARCHIVE_BYTES,
} from "../api/target/students";

import {
  getMockAssignmentByToken,
} from "./assignment-write-handlers";

import {
  getMockCurrentUser,
} from "./auth-handlers";

import {
  DEMO_STUDENT_ID,
  getMockWork,
  isMockWorkAttemptOpen,
  openMockWorkAttempt,
  resetMockWorkStore,
  saveMockWork,
} from "./student-submission-store";

function apiError(
  status: number,
  code: string,
  message: string,
) {
  return HttpResponse.json(
    { code, message },
    { status },
  );
}

function currentStudent() {
  const user = getMockCurrentUser();

  if (user?.role === "student") {
    return {
      id: user.id,
      fullName: user.fullName,
    };
  }

  // Старые тесты используют студентский API
  // без отдельной авторизации.
  return {
    id: DEMO_STUDENT_ID,
    fullName: "Студент (демо)",
  };
}

export function resetMockStudentSubmissions() {
  resetMockWorkStore();
}

// Совместимость с тестами ручного сброса.
// При наличии студенческой сессии
// открываем попытку именно этого студента.
export function openMockStudentAttempt(
  token: string,
) {
  const assignment =
    getMockAssignmentByToken(token);

  if (!assignment) {
    return;
  }

  const student = currentStudent();

  const work = getMockWork(
    assignment.id,
    student.id,
  );

  if (!work) {
    return;
  }

  openMockWorkAttempt(
    assignment.id,
    student.id,
    work.receipt.submissionId,
  );
}

export const studentHandlers = [
  http.get(
    "*/api/submit/:token",
    ({ params }) => {
      const token = String(
        params.token,
      );

      const assignment =
        getMockAssignmentByToken(
          token,
        );

      if (!assignment) {
        return apiError(
          404,
          "NOT_FOUND",
          "Ссылка на задание не найдена.",
        );
      }

      const student = currentStudent();

      const work = getMockWork(
        assignment.id,
        student.id,
      );

      const form: SubmissionForm = {
        limits: {
          javaVersion: 17,
          maxArchiveSizeBytes: MAX_ARCHIVE_BYTES,
          maxFileSizeBytes: 5000000,
          maxUncompressedSizeBytes: 100000000,
          maxEntries: 1000,
          maxDepth: 20,
        },
        title: assignment.title,
        teacherFullName:
          "Иванов Игорь Петрович",
        currentSubmission:
          work?.receipt ?? null,
        canSubmit:
          isMockWorkAttemptOpen(
            assignment.id,
            student.id,
          ),
      };

      return HttpResponse.json(form);
    },
  ),

  http.post(
    "*/api/submit/:token",
    async ({
      params,
      request,
    }) => {
      const token = String(
        params.token,
      );

      const assignment =
        getMockAssignmentByToken(
          token,
        );

      if (!assignment) {
        return apiError(
          404,
          "NOT_FOUND",
          "Ссылка на задание не найдена.",
        );
      }

      const student = currentStudent();

      if (
        !isMockWorkAttemptOpen(
          assignment.id,
          student.id,
        )
      ) {
        return apiError(
          409,
          "SUBMISSION_ALREADY_ACCEPTED",
          "Работа уже принята.",
        );
      }

      let data: FormData;

      try {
        data = await request.formData();
      } catch {
        return apiError(
          422,
          "FILE_REQUIRED",
          "Необходимо выбрать ZIP-архив.",
        );
      }

      const files = data.getAll("file");

      if (files.length === 0) {
        return apiError(
          422,
          "FILE_REQUIRED",
          "Необходимо выбрать ZIP-архив.",
        );
      }

      if (files.length !== 1) {
        return apiError(
          422,
          "MULTIPLE_FILES",
          "Разрешён только один файл.",
        );
      }

      const file = files[0];

      if (
        !file ||
        typeof file !== "object" ||
        !("name" in file) ||
        !("size" in file) ||
        !("arrayBuffer" in file) ||
        typeof file.name !== "string" ||
        typeof file.size !== "number" ||
        typeof file.arrayBuffer !== "function"
      ) {
        return apiError(
          422,
          "FILE_REQUIRED",
          "Необходимо выбрать ZIP-архив.",
        );
      }

      if (
        !file.name
          .toLowerCase()
          .endsWith(".zip")
      ) {
        return apiError(
          422,
          "INVALID_ARCHIVE",
          "Допустим только файл .zip.",
        );
      }

      if (file.size === 0) {
        return apiError(
          422,
          "INVALID_ARCHIVE",
          "Нельзя отправить пустой файл.",
        );
      }

      if (
        file.size > MAX_ARCHIVE_BYTES
      ) {
        return apiError(
          413,
          "ARCHIVE_TOO_LARGE",
          "Размер файла превышает 10 МБ.",
        );
      }

      let sources;
      try {
        const bytes = new Uint8Array(await file.arrayBuffer());
        let remaining = 100000000;
        const contents = unzipSync(bytes, {
          filter(entry) {
            remaining -= entry.originalSize;
            if (remaining < 0 || entry.originalSize > 5000000) throw new Error();
            return !entry.name.endsWith("/");
          },
        });
        sources = Object.entries(contents).map(([relativePath, data]) => ({
          relativePath,
          sizeBytes: data.length,
          source: new TextDecoder("utf-8", { fatal: true }).decode(data),
        }));
        if (!sources.some(file => file.sizeBytes) || sources.some(file => !file.relativePath.endsWith(".java"))) {
          throw new Error();
        }
      } catch {
        return apiError(422, "INVALID_ARCHIVE", "Некорректный архив.");
      }

      if (
        !isMockWorkAttemptOpen(
          assignment.id,
          student.id,
        )
      ) {
        return apiError(
          409,
          "SUBMISSION_ALREADY_ACCEPTED",
          "Работа уже принята.",
        );
      }

      const receipt = saveMockWork(
        assignment.id,
        sources,
        file.size,
        student.id,
        student.fullName,
      );

      return HttpResponse.json(
        receipt,
        { status: 201 },
      );
    },
  ),
];
