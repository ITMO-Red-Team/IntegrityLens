
import {
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import {
  QueryClient,
  QueryClientProvider,
} from "@tanstack/react-query";
import {
  MemoryRouter,
  Route,
  Routes,
} from "react-router-dom";
import { http, HttpResponse } from "msw";
import {
  describe,
  expect,
  it,
} from "vitest";

import { SubmissionPage } from "./SubmissionPage";
import { server } from "../../test/setup";
import {
  MOCK_IDS,
  mockSubmissions,
} from "../../mocks/target-fixtures";

const submissionId =
  mockSubmissions[MOCK_IDS.success]
    ?.items[0]?.submissionId;

if (!submissionId) {
  throw new Error(
    "В фикстурах отсутствует тестовая работа",
  );
}

function renderPage(
  assignmentId = MOCK_IDS.success,
  workId = submissionId,
) {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: {
        retry: false,
      },
    },
  });

  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter
        initialEntries={[
          `/assignments/${assignmentId}/submissions/${workId}`,
        ]}
      >
        <Routes>
          <Route
            path="/assignments/:assignmentId/submissions/:submissionId"
            element={<SubmissionPage />}
          />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("Детальный просмотр работы", () => {
  it("показывает оценку Structsim, исходный код и похожие работы без AI", async () => {
    const javaSource = "public class Example {}";

    server.use(
      http.get(
        "*/api/submissions/:submissionId/files/:fileId",
        () =>
          new HttpResponse(javaSource, {
            headers: {
              "Content-Type":
                "text/plain; charset=utf-8",
            },
          }),
      ),
    );

    const { container } = renderPage();

    await waitFor(() => {
      const code = container.querySelector("pre code");

      expect(code).not.toBeNull();
      expect(code).toHaveTextContent(javaSource);
    });

    expect(
      screen.getByRole("heading", {
        name: "Сходство",
      }),
    ).toBeInTheDocument();

    expect(
      screen.queryByText("ИИ-генерация"),
    ).not.toBeInTheDocument();

    expect(
      screen.getByRole("heading", {
        name: "Похожие работы",
      }),
    ).toBeInTheDocument();

    expect(
      container.querySelectorAll("[data-suspicious]"),
    ).toHaveLength(0);
  });

  it("сохраняет исходный UTF-8 код без AI-подсветки", async () => {
    const javaSource = [
      "public class Example {",
      "    // Проверка UTF-8",
      '    String text = "Привет, мир!";',
      "    boolean result = 1 < 2 && 3 > 2;",
      "}",
      "",
    ].join("\n");

    server.use(
      http.get(
        "*/api/submissions/:submissionId/files/:fileId",
        () =>
          new HttpResponse(javaSource, {
            headers: {
              "Content-Type":
                "text/plain; charset=utf-8",
            },
          }),
      ),
    );

    const { container } = renderPage();

    await waitFor(() => {
      const code = container.querySelector("pre code");

      expect(code).not.toBeNull();
      expect(code?.textContent).toBe(javaSource);
    });

    expect(
      container.querySelectorAll("[data-suspicious]"),
    ).toHaveLength(0);

    expect(
      screen.queryByText(
        "Подозрительные участки ИИ-генерации",
      ),
    ).not.toBeInTheDocument();
  });

  it("не скрывает результаты при ошибке загрузки кода", async () => {
    server.use(
      http.get(
        "*/api/submissions/:submissionId/files/:fileId",
        () =>
          HttpResponse.json(
            {
              code: "SERVICE_UNAVAILABLE",
              message: "Исходник временно недоступен",
            },
            { status: 503 },
          ),
      ),
    );

    renderPage();

    expect(
      await screen.findByRole("alert"),
    ).toHaveTextContent(
      "Исходник временно недоступен",
    );

    expect(
      screen.getByRole("heading", {
        name: "Похожие работы",
      }),
    ).toBeInTheDocument();

    expect(
      screen.getByText("Сходство"),
    ).toBeInTheDocument();

    expect(
      screen.queryByText("ИИ-генерация"),
    ).not.toBeInTheDocument();
  });
});
