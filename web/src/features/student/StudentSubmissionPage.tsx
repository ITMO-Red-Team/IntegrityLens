
import { useState } from "react";
import {
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { Link, useParams } from "react-router-dom";

import { ApiError } from "../../api/target/client";
import {
  getSubmissionForm,
  submitArchive,
  validateArchive,
  MAX_ARCHIVE_BYTES,
  type SubmissionReceipt,
} from "../../api/target/students";

function formatDate(value: string): string {
  const date = new Date(value);

  if (Number.isNaN(date.getTime())) {
    return value;
  }

  return new Intl.DateTimeFormat("ru-RU", {
    dateStyle: "short",
    timeStyle: "short",
  }).format(date);
}

function errorMessage(error: unknown): string {
  return error instanceof ApiError
    ? error.message
    : "Не удалось выполнить запрос. Попробуйте ещё раз.";
}

export function StudentSubmissionPage() {
  const { token } = useParams<{ token: string }>();
  const queryClient = useQueryClient();

  const [file, setFile] = useState<File | null>(null);
  const [fileError, setFileError] = useState("");
  const [needsVerification, setNeedsVerification] =
    useState(false);

  const [receipt, setReceipt] =
    useState<SubmissionReceipt | null>(null);

  const formQuery = useQuery({
    queryKey: ["target", "student-form", token ?? ""],
    queryFn: () => getSubmissionForm(token!),
    enabled: !!token,
    retry: false,
  });

  const submission = useMutation({
    mutationFn: (selectedFile: File) =>
      submitArchive(
        token!,
        selectedFile,
        formQuery.data?.limits?.maxArchiveSizeBytes,
      ),

    onSuccess: (result) => {
      setReceipt(result);
      setNeedsVerification(false);

      void queryClient.invalidateQueries({
        queryKey: ["target", "student-form", token ?? ""],
      });
    },

    onError: async (error) => {
      if (
        !(error instanceof ApiError) ||
        error.status === 409 ||
        error.status >= 500
      ) {
        setNeedsVerification(true);

        const checked = await formQuery.refetch();

        if (checked.isSuccess) {
          setNeedsVerification(false);
        }
      }
    },
  });

  function selectFile(selected: File | null) {
    setFile(selected);
    setFileError("");
    submission.reset();

    if (!selected) {
      return;
    }

    const problem = validateArchive(
      selected,
      formQuery.data?.limits?.maxArchiveSizeBytes,
    );

    setFileError(problem ?? "");
  }

  async function verifySubmission() {
    const checked = await formQuery.refetch();

    if (checked.isSuccess) {
      setNeedsVerification(false);
    }
  }

  if (!token) {
    return (
      <section role="alert" className="panel p-6">
        Отсутствует ссылка на задание.
      </section>
    );
  }

  if (formQuery.isPending) {
    return (
      <div role="status" className="py-10 text-center text-muted">
        Загружаем задание...
      </div>
    );
  }

  if (formQuery.isError) {
    return (
      <section role="alert" className="panel p-6">
        <h1 className="mb-3 text-xl font-semibold">
          Не удалось открыть задание
        </h1>

        <p className="mb-4 text-muted">
          {errorMessage(formQuery.error)}
        </p>

        <button
          type="button"
          className="btn btn-primary"
          disabled={formQuery.isFetching}
          onClick={() => void verifySubmission()}
        >
          Повторить
        </button>
      </section>
    );
  }

  const form = formQuery.data;
  const accepted = receipt ?? form.currentSubmission;

  const maxArchiveBytes =
    form.limits?.maxArchiveSizeBytes ?? MAX_ARCHIVE_BYTES;

  if (receipt) {
    return (
      <section className="panel mx-auto max-w-2xl p-8">
        <div
          className="mb-3 text-3xl text-green-700"
          aria-hidden="true"
        >
          ✓
        </div>

        <h1 className="mb-4 text-2xl font-semibold">
          Работа принята
        </h1>

        <p className="mb-2">{form.title}</p>

        <p className="mb-5 text-sm text-muted">
          Отправлено: {formatDate(receipt.submittedAt)}
        </p>

        {file && (
          <p className="mb-5 font-mono text-sm">
            ZIP-архив · {receipt.archiveSizeBytes} байт
          </p>
        )}

        <Link
          to={`/submit/${encodeURIComponent(token)}`}
          className="btn btn-primary"
          onClick={() => {
            setReceipt(null);
            setFile(null);
            setFileError("");
            submission.reset();
          }}
        >
          К странице задания
        </Link>
      </section>
    );
  }

  return (
    <div className="mx-auto flex max-w-2xl flex-col gap-5">
      <div>
        <h1 className="mb-2 text-2xl font-semibold">
          {form.title}
        </h1>

        <p className="text-sm text-muted">
          Преподаватель: {form.teacherFullName}
        </p>
      </div>

      {!form.canSubmit ? (
        <section className="panel p-6">
          <h2 className="mb-3 text-xl font-semibold">
            Работа уже принята
          </h2>

          <p className="mb-4 text-muted">
            {accepted
              ? `Работа принята ${formatDate(
                  accepted.submittedAt,
                )}.`
              : "Отправка работы сейчас недоступна."}
          </p>

          <p className="text-sm text-muted">
            Повторная сдача возможна после сброса
            попытки преподавателем.
          </p>

          <button
            type="button"
            className="btn mt-5"
            disabled={formQuery.isFetching}
            onClick={() => void verifySubmission()}
          >
            Проверить доступность повторной сдачи
          </button>
        </section>
      ) : (
        <section className="panel p-6">
          <h2 className="mb-3 text-xl font-semibold">
            Сдача работы
          </h2>

          <p className="mb-5 text-sm text-muted">
            Один ZIP до {maxArchiveBytes / 1_000_000} МБ.
            Только .java в UTF-8 и каталоги,
            Java {form.limits?.javaVersion ?? 17}.
            Хотя бы один непустой Java-исходник.
          </p>

          {form.limits && (
            <details className="mb-4 text-sm">
              <summary className="cursor-pointer font-medium">
                Ограничения распаковки
              </summary>

              <ul className="mt-2 list-disc space-y-1 pl-5 text-muted">
                <li>
                  До {form.limits.maxEntries} записей в архиве.
                </li>
                <li>
                  Глубина вложенности до {form.limits.maxDepth}.
                </li>
                <li>
                  Размер одного файла до{" "}
                  {form.limits.maxFileSizeBytes} байт.
                </li>
                <li>
                  Общий размер после распаковки до{" "}
                  {form.limits.maxUncompressedSizeBytes} байт.
                </li>
              </ul>
            </details>
          )}

          {accepted && (
            <p className="mb-5 rounded-md bg-sunk p-3 text-sm">
              Предыдущая работа принята{" "}
              {formatDate(accepted.submittedAt)}.
              Преподаватель разрешил повторную сдачу.
              Новая работа заменит её как текущую.
            </p>
          )}

          <label className="mb-4 flex flex-col gap-2 rounded-xl border-2 border-dashed border-line bg-sunk p-5">
            <span className="font-medium">ZIP-архив</span>

            <input
              type="file"
              accept=".zip"
              className="field w-full"
              disabled={
                submission.isPending || needsVerification
              }
              onChange={(event) => {
                const files = event.target.files;

                if (files && files.length > 1) {
                  selectFile(null);
                  setFileError(
                    "Разрешён только один ZIP-архив.",
                  );
                  return;
                }

                selectFile(files?.[0] ?? null);
              }}
            />
          </label>

          {file && (
            <p className="mb-3 font-mono text-sm wrap-anywhere">
              {file.name} · {file.size} байт
            </p>
          )}

          {fileError && (
            <p role="alert" className="mb-4 text-red-700">
              {fileError}
            </p>
          )}

          {submission.isError && (
            <div role="alert" className="mb-4 text-red-700">
              {submission.error instanceof ApiError && (
                <strong className="block text-sm">
                  {submission.error.code}
                </strong>
              )}

              <p>{errorMessage(submission.error)}</p>

              <p className="mt-1 text-sm">
                Архив не подтверждён.
                При отклонении попытка не расходуется.
              </p>
            </div>
          )}

          {needsVerification && (
            <div
              className="mb-4 rounded-md bg-sunk p-3 text-sm"
              role="status"
            >
              <p className="mb-2">
                Не удалось подтвердить состояние сдачи.
                Перед повторной отправкой проверьте его.
              </p>

              <button
                type="button"
                className="btn"
                disabled={formQuery.isFetching}
                onClick={() => void verifySubmission()}
              >
                Проверить состояние
              </button>
            </div>
          )}

          <button
            type="button"
            className="btn btn-primary"
            disabled={
              !file ||
              !!fileError ||
              submission.isPending ||
              needsVerification ||
              formQuery.isFetching
            }
            onClick={() => {
              if (file) {
                submission.mutate(file);
              }
            }}
          >
            {submission.isPending
              ? "Отправляем..."
              : "Отправить работу"}
          </button>

          <p className="mt-4 text-sm text-muted">
            Работу можно отправить один раз.
            Повторную попытку открывает преподаватель.
          </p>
        </section>
      )}
    </div>
  );
}
