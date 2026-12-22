
import {
  render,
  screen,
  within,
} from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { describe, expect, it, vi } from "vitest";

import { App } from "../../App";
import { server } from "../../test/setup";
import {
  MOCK_IDS,
  mockSubmissions,
} from "../../mocks/target-fixtures";

function authenticateTeacher() {
  server.use(
    http.get("*/api/auth/me", () =>
      HttpResponse.json({
        id: "00000000-0000-4000-8000-000000000901",
        fullName: "Иванов Игорь Петрович",
        role: "teacher",
      }),
    ),
  );
}

const items =
  mockSubmissions[MOCK_IDS.success]?.items ?? [];

function mockSortedSubmissions() {
  const requests = vi.fn();

  server.use(
    http.get(
      "*/api/assignments/:assignmentId/submissions",
      ({ request }) => {
        const url = new URL(request.url);

        requests(
          url.searchParams.get("sort"),
          url.searchParams.get("page"),
          url.searchParams.get("pageSize"),
        );

        return HttpResponse.json({
          page: 1,
          pageSize: 20,
          total: items.length,
          items,
        });
      },
    ),
  );

  return requests;
}

describe("Серверная сортировка работ", () => {
  it("запрашивает работы по сходству и сохраняет порядок API", async () => {
    authenticateTeacher();

    const requests = mockSortedSubmissions();

    render(
      <App
        initialEntries={[
          `/assignments/${MOCK_IDS.success}`,
        ]}
      />,
    );

    const table = await screen.findByRole("table");

    expect(requests).toHaveBeenCalledWith(
      "similarity",
      "1",
      "20",
    );

    const links = within(table).getAllByRole("link", {
      name: /^Открыть работу /,
    });

    expect(
      links.map((link) => link.getAttribute("href")),
    ).toEqual(
      items.map(
        (item) =>
          `/assignments/${MOCK_IDS.success}/submissions/${item.submissionId}`,
      ),
    );

    expect(
      screen.queryByRole("combobox", {
        name: "Сортировка работ",
      }),
    ).not.toBeInTheDocument();
  });

  it("игнорирует устаревшую AI-сортировку из URL", async () => {
    authenticateTeacher();

    const requests = mockSortedSubmissions();

    render(
      <App
        initialEntries={[
          `/assignments/${MOCK_IDS.success}?sort=ai`,
        ]}
      />,
    );

    await screen.findByRole("table");

    expect(requests).toHaveBeenCalledWith(
      "similarity",
      "1",
      "20",
    );

    expect(
      requests.mock.calls.every(
        ([sort]) => sort === "similarity",
      ),
    ).toBe(true);
  });
});
