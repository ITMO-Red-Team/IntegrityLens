
import type { components } from "./schema";
import { apiRequest, ApiError } from "./client";

export type SubmissionForm =
  components["schemas"]["SubmissionForm"];

export type SubmissionReceipt =
  components["schemas"]["SubmissionReceipt"];

export const MAX_ARCHIVE_BYTES = 10_000_000;

const BASE =
  (import.meta.env.VITE_API_BASE as string | undefined) || "";

function submissionUrl(token: string): string {
  return new URL(
    `${BASE}/api/submit/${encodeURIComponent(token)}`,
    window.location.origin,
  ).toString();
}

export async function getSubmissionForm(
  token: string,
): Promise<SubmissionForm> {
  return apiRequest<SubmissionForm>(
    `/submit/${encodeURIComponent(token)}`,
  );
}

export function validateArchive(
  file: File,
  maxBytes = MAX_ARCHIVE_BYTES,
): string | null {
  if (!file.name.endsWith(".zip")) {
    return "Допустим только файл с расширением .zip.";
  }

  if (!file.size) {
    return "Выберите непустой ZIP-архив.";
  }

  if (file.size > maxBytes) {
    return "Превышен допустимый размер ZIP-архива.";
  }

  return null;
}

export async function submitArchive(
  token: string,
  file: File,
  maxBytes = MAX_ARCHIVE_BYTES,
): Promise<SubmissionReceipt> {
  const validationError = validateArchive(file, maxBytes);

  if (validationError) {
    throw new ApiError(
      422,
      "FILE_VALIDATION_ERROR",
      validationError,
    );
  }

  const data = new FormData();
  data.append("file", file);

  const response = await fetch(submissionUrl(token), {
    method: "POST",
    credentials: "same-origin",
    body: data,
  });

  if (!response.ok) {
    let details: Record<string, unknown> = {};
    let code = `HTTP_${response.status}`;
    let message = `Сервер вернул ошибку ${response.status}`;

    try {
      const body = (await response.json()) as {
        code?: string;
        message?: string;
        details?: Record<string, unknown>;
      };

      if (typeof body.code === "string") {
        code = body.code;
      }

      if (typeof body.message === "string") {
        message = body.message;
      }

      if (body.details && typeof body.details === "object") {
        details = body.details;
      }
    } catch {
    }

    throw new ApiError(
      response.status,
      code,
      message,
      details,
    );
  }

  return (await response.json()) as SubmissionReceipt;
}
