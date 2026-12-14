
import {
  useEffect,
  useRef,
  useState,
} from "react";
import { useQuery } from "@tanstack/react-query";
import { ArchiveTree } from "./ArchiveTree";
import { Link, useParams } from "react-router-dom";

import { api, ApiError } from "../../api/target/client";
import {
  usePair,
  useSubmission,
} from "../../api/target/hooks";

import type {
  Score,
  PairResult,
} from "../../api/target/types";

type Fragment =
  PairResult["methods"]["structsim"]["fragments"][number];

type Side = "a" | "b";

function errorMessage(error: unknown): string {
  return error instanceof ApiError
    ? error.message
    : "Не удалось загрузить данные. Попробуйте ещё раз.";
}

function scoreText(score: Score): string {
  switch (score.status) {
    case "pending":
      return "В анализе…";
    case "failed":
      return "Ошибка анализа";
    case "not_applicable":
      return "Нет данных";
    case "ok":
      return score.value === null
        ? "Нет данных"
        : score.value.toFixed(2);
  }
}

function CodePane({
  label,
  files,
  fileId,
  onFileChange,
  submissionId,
  fragments,
  selectedFragment,
  side,
  onSelectFragment,
}: {
  label: string;
  files: PairResult["filesA"];
  fileId: string | undefined;
  onFileChange: (id: string) => void;
  submissionId: string;
  fragments: Fragment[];
  selectedFragment: number | null;
  side: Side;
  onSelectFragment: (index: number, sourceSide: Side | null) => void;
}) {
  const codeContainerRef = useRef<HTMLDivElement>(null);

  const sourceQuery = useQuery({
    queryKey: [
      "target",
      "source",
      submissionId, fileId,
    ],
    queryFn: () => api.getSource(submissionId, fileId!),
    enabled: !!fileId,
    retry: false,
  });

  const lines =
    sourceQuery.data?.split(/\r\n|\r|\n/) ?? [];

  useEffect(() => {
    if (
      selectedFragment === null ||
      !sourceQuery.isSuccess
    ) {
      return;
    }

    const fragment = fragments[selectedFragment];
    if (fragment?.[side].fileId !== fileId) return;
    const firstLine = fragment?.[side].startLine;

    if (
      firstLine === undefined ||
      !Number.isInteger(firstLine) ||
      firstLine < 1
    ) {
      return;
    }

    const target = codeContainerRef.current?.querySelector(
      `[data-line="${firstLine}"]`,
    );

    if (
      target &&
      typeof target.scrollIntoView === "function"
    ) {
      target.scrollIntoView({
        behavior: "smooth",
        block: "center",
        inline: "nearest",
      });
    }
  }, [
    selectedFragment,
    sourceQuery.isSuccess,
    sourceQuery.data,
    fileId,
    fragments,
    side,
  ]);

  return (
    <section
      role="region"
      aria-label={`Код работы ${label}`}
      className="panel min-w-0 overflow-hidden"
    >
      <div className="flex items-center justify-between gap-3 border-b border-line bg-sunk p-4">
        <h2 className="font-mono font-semibold">
          {label}
        </h2>

        <select aria-label={`Файл ${label}`} className="min-w-0 bg-sunk p-2" value={fileId}
          onChange={event => onFileChange(event.target.value)}>
          {files.map(file => <option key={file.fileId} value={file.fileId}>{file.relativePath}</option>)}
        </select>
      </div>
      <ArchiveTree files={files} selected={fileId} onSelect={onFileChange} label={`Дерево файлов ${label}`} />

      {sourceQuery.isPending && (
        <p role="status" className="p-5 text-muted">
          Загружаем исходный код...
        </p>
      )}

      {sourceQuery.isError && (
        <div role="alert" className="p-5">
          <p className="mb-3 text-red-700">
            {errorMessage(sourceQuery.error)}
          </p>

          <button
            type="button"
            className="btn"
            onClick={() =>
              void sourceQuery.refetch()
            }
          >
            Повторить загрузку
          </button>
        </div>
      )}

      {sourceQuery.isSuccess && (
        <div
          ref={codeContainerRef}
          className="max-h-[560px] overflow-auto"
          data-code-scroll={side}
        >
          <div className="min-w-max py-3 font-mono text-xs leading-6">
            {lines.map((line, index) => {
              const lineNumber = index + 1;

              const matchingFragments = fragments
                .map((fragment, fragmentIndex) => ({
                  range: fragment[side],
                  fragmentIndex,
                }))
                .filter(({ range }) =>
                  range.fileId === fileId && range.startLine <= lineNumber && lineNumber <= range.endLine,
                );

              const isMatching =
                matchingFragments.length > 0;

              const isSelected =
                selectedFragment !== null &&
                matchingFragments.some(
                  ({ fragmentIndex }) =>
                    fragmentIndex === selectedFragment,
                );

              const content = (
                <>
                  <span
                    aria-hidden="true"
                    className={
                      `mr-4 inline-block w-12 shrink-0 select-none border-r border-line pr-3 text-right ` +
                      (isMatching ? "structsim-line-number" : "text-muted")
                    }
                  >
                    {lineNumber}
                  </span>

                  <span className="whitespace-pre pr-5">
                    {line || " "}
                  </span>
                </>
              );

              if (!isMatching) {
                return (
                  <div
                    key={lineNumber}
                    data-line={lineNumber}
                    className="flex min-w-max"
                  >
                    {content}
                  </div>
                );
              }

              const firstMatch =
                matchingFragments[0]?.fragmentIndex;

              return (
                <button
                  key={lineNumber}
                  type="button"
                  data-line={lineNumber}
                  data-matching="true"
                  data-selected={
                    isSelected ? "true" : undefined
                  }
                  aria-pressed={isSelected}
                  aria-label={
                    `${label}, строка ${lineNumber}, ` +
                    "показать совпадение"
                  }
                  title="Перейти к соответствующему фрагменту"
                  className={
                    `structsim-match flex min-w-max w-full cursor-pointer ` +
                    `text-left font-mono text-xs leading-6 ` +
                    `focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent`
                  }
                  onClick={() => {
                    if (firstMatch !== undefined) {
                      onSelectFragment(firstMatch, side);
                    }
                  }}
                >
                  {content}
                </button>
              );
            })}
          </div>
        </div>
      )}
    </section>
  );
}

function FragmentPicker({
  files,
  fragments,
  selected,
  onSelect,
}: {
  fragments: Fragment[];
  files: Map<string, string>;
  selected: number | null;
  onSelect: (index: number) => void;
}) {
  if (fragments.length === 0) {
    return (
      <p className="text-sm text-muted">
        Совпадающие фрагменты не найдены.
      </p>
    );
  }

  return (
    <div
      role="group"
      aria-label="Совпадающие фрагменты"
      className="flex flex-wrap gap-2"
    >
      {fragments.map((fragment, index) => {
        const active = selected === index;

        return (
          <button
            key={index}
            type="button"
            aria-pressed={active}
            onClick={() => onSelect(index)}
            className={
              active
                ? "rounded-full border border-amber-500 bg-amber-200 px-3 py-1.5 text-sm font-semibold text-amber-950"
                : "rounded-full border border-amber-200 bg-amber-50 px-3 py-1.5 text-sm text-amber-950 hover:bg-amber-100"
            }
          >
            {index + 1} ·{" "}
            {files.get(fragment.a.fileId)} {fragment.a.startLine}–{fragment.a.endLine}
            {" ↔ "}
            {files.get(fragment.b.fileId)} {fragment.b.startLine}–{fragment.b.endLine}
          </button>
        );
      })}
    </div>
  );
}

export function SubmissionPairPage() {
  const { assignmentId, a, b } =
    useParams<{
      assignmentId: string;
      a: string;
      b: string;
    }>();

  const pairQuery = usePair(
    assignmentId,
    a,
    b,
  );

  const mainSubmissionQuery = useSubmission(
    assignmentId,
    a,
  );

  const [
    selectedFragment,
    setSelectedFragment,
  ] = useState<number | null>(null);

  const [
    selectionOrigin,
    setSelectionOrigin,
  ] = useState<Side | null>(null);

  const [selection, setSelection] = useState<Partial<Record<Side, string>>>({});

  function selectFragment(
    index: number,
    origin: Side | null,
  ) {
    setSelectionOrigin(origin);
    setSelectedFragment(index);
  }

  if (!assignmentId || !a || !b) {
    return (
      <section role="alert" className="panel p-6">
        Некорректная ссылка на сравнение.
      </section>
    );
  }

  if (a === b) {
    return (
      <section role="alert" className="panel p-6">
        Для сравнения нужны две разные работы.
      </section>
    );
  }

  if (pairQuery.isPending) {
    return (
      <div
        role="status"
        className="py-10 text-center text-muted"
      >
        Загружаем сравнение...
      </div>
    );
  }

  if (pairQuery.isError) {
    return (
      <section role="alert" className="panel p-6">
        <h1 className="mb-3 text-xl font-semibold">
          Не удалось сравнить работы
        </h1>

        <p className="mb-4 text-muted">
          {errorMessage(pairQuery.error)}
        </p>

        <button
          type="button"
          className="btn btn-primary"
          onClick={() =>
            void pairQuery.refetch()
          }
        >
          Повторить
        </button>
      </section>
    );
  }

  const pair = pairQuery.data;
  const fragments =
    pair.methods.structsim.fragments;

  const active =
    selectedFragment !== null &&
    selectedFragment >= 0 &&
    selectedFragment < fragments.length
      ? selectedFragment
      : null;

  const files = new Map([...pair.filesA, ...pair.filesB].map(file => [file.fileId, file.relativePath]));
  const match = active === null ? null : fragments[active];
  const current = {
    a: match?.a.fileId ?? pair.filesA.find(file => file.fileId === selection.a)?.fileId ?? pair.filesA[0]?.fileId,
    b: match?.b.fileId ?? pair.filesB.find(file => file.fileId === selection.b)?.fileId ?? pair.filesB[0]?.fileId,
  };

  function changeFile(side: Side, fileId: string) {
    setSelectedFragment(null);
    setSelection({ ...current, [side]: fileId });
  }

  const similarWork =
    mainSubmissionQuery.data?.similar.find(
      (item) => item.submissionId === b,
    );

  const otherAssignmentId =
    similarWork?.assignmentId;

  return (
    <div className="flex flex-col gap-5">
      <nav className="text-sm text-muted">
        <Link
          to={
            `/assignments/${assignmentId}` +
            `/submissions/${a}`
          }
          className="text-accent hover:underline"
        >
          ← Похожие работы
        </Link>
      </nav>

      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold">
            Сравнение двух работ
          </h1>

          <p className="mt-1 text-sm text-muted">
            Сопоставление исходного
            Java-кода методом Structsim
          </p>
        </div>

        <span
          aria-label="Оценка сходства"
          className="rounded-lg bg-sunk px-4 py-2 font-mono text-xl font-semibold"
        >
          {scoreText(pair.score)}
        </span>
      </div>

      {pair.score.status === "failed" && (
        <p
          role="alert"
          className="panel p-4 text-red-700"
        >
          {pair.score.reason ? `${pair.score.reason.code} · ${pair.score.reason.message}${pair.score.reason.relativePath ? ` · ${pair.score.reason.relativePath}` : ""}` : "Не удалось выполнить анализ сходства."}
        </p>
      )}

      {pair.score.status === "pending" && (
        <p
          role="status"
          className="panel p-4 text-muted"
        >
          Анализ сходства ещё выполняется.
        </p>
      )}

      <section className="panel p-4">
        <h2 className="mb-3 font-semibold">
          Совпадающие участки
        </h2>

        <p className="mb-3 text-sm text-muted">
          Выберите фрагмент или нажмите
          на подсвеченную строку: связанный
          участок откроется во второй панели.
        </p>

        <FragmentPicker
          files={files}
          fragments={fragments}
          selected={active}
          onSelect={(index) =>
            selectFragment(index, null)
          }
        />
      </section>

      <div className="grid items-start gap-4 lg:grid-cols-2">
        <CodePane
          label="Работа A"
          submissionId={a}
          fragments={fragments}
          selectedFragment={active}
          files={pair.filesA}
          fileId={current.a}
          onFileChange={id => changeFile("a", id)}
          side="a"
          onSelectFragment={selectFragment}
        />

        <CodePane
          label="Работа B"
          submissionId={b}
          fragments={fragments}
          selectedFragment={active}
          files={pair.filesB}
          fileId={current.b}
          onFileChange={id => changeFile("b", id)}
          side="b"
          onSelectFragment={selectFragment}
        />
      </div>

      {selectionOrigin && active !== null && (
        <p role="status" className="text-sm text-muted">
          Выбран фрагмент {active + 1}.
          Связанная область работы{" "}
          {selectionOrigin === "a" ? "B" : "A"}{" "}
          выделена и прокручена к совпадению.
        </p>
      )}

      <div className="flex flex-wrap gap-3">
        <Link
          to={
            `/assignments/${assignmentId}` +
            `/submissions/${a}`
          }
          className="btn"
        >
          Вернуться к работе A
        </Link>

        {otherAssignmentId ? (
          <Link
            to={
              `/assignments/${otherAssignmentId}` +
              `/submissions/${b}`
            }
            className="btn btn-primary"
          >
            Открыть работу B как основную
          </Link>
        ) : mainSubmissionQuery.isPending ? (
          <span role="status" className="text-sm text-muted">
            Определяем задание второй работы...
          </span>
        ) : (
          <span className="text-sm text-muted">
            Переход к работе B недоступен:
            не удалось определить её задание.
          </span>
        )}
      </div>

      <p className="text-sm text-muted">
        Оценка сходства — основание
        для ручной проверки, а не
        доказательство нарушения.
      </p>
    </div>
  );
}
