
import {
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";

import userEvent from "@testing-library/user-event";

import {
  QueryClient,
  QueryClientProvider,
} from "@tanstack/react-query";

import {
  MemoryRouter,
  Route,
  Routes,
} from "react-router-dom";

import {
  beforeEach,
  describe,
  expect,
  it,
  vi,
} from "vitest";

import { SubmissionPairPage } from "./SubmissionPairPage";
import { api } from "../../api/target/client";

const { pair } = vi.hoisted(() => ({
  pair: {
    score: {
      status: "ok",
      value: 0.85,
    },

    filesA: [
      {
        fileId: "a1",
        relativePath: "src/Main.java",
        sizeBytes: 100,
      },
      {
        fileId: "a2",
        relativePath: "src/utils/Helper.java",
        sizeBytes: 200,
      },
    ],

    filesB: [
      {
        fileId: "b1",
        relativePath: "app/Main.java",
        sizeBytes: 120,
      },
      {
        fileId: "b2",
        relativePath: "app/utils/Helper.java",
        sizeBytes: 220,
      },
    ],

    methods: {
      structsim: {
        fragments: [
          {
            a: {
              fileId: "a2",
              startLine: 2,
              endLine: 3,
            },
            b: {
              fileId: "b2",
              startLine: 2,
              endLine: 3,
            },
          },
        ],
      },
    },
  },
}));

vi.mock("../../api/target/hooks", () => ({
  usePair: () => ({
    data: pair,
    isPending: false,
    isError: false,
  }),

  useSubmission: () => ({
    data: {
      similar: [
        {
          submissionId: "work-b",
          assignmentId: "assignment-b",
        },
      ],
    },
    isPending: false,
    isError: false,
  }),
}));

vi.mock("../../api/target/client", () => ({
  ApiError: class ApiError extends Error {},

  api: {
    getSource: vi.fn(),
  },
}));

const sources: Record<string, string> = {
  a1: "class MainA {\n}\n",
  a2: "class HelperA {\n  int value = 1;\n}\n",
  b1: "class MainB {\n}\n",
  b2: "class HelperB {\n  int value = 1;\n}\n",
};

function renderPage() {
  const client = new QueryClient({
    defaultOptions: {
      queries: {
        retry: false,
      },
    },
  });

  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter
        initialEntries={[
          "/assignments/assignment-a/pairs/work-a/work-b",
        ]}
      >
        <Routes>
          <Route
            path="/assignments/:assignmentId/pairs/:a/:b"
            element={<SubmissionPairPage />}
          />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

async function getPanes() {
  const paneA = await screen.findByRole("region", {
    name: "Код работы Работа A",
  });

  const paneB = await screen.findByRole("region", {
    name: "Код работы Работа B",
  });

  await within(paneA).findByText(/class MainA/);
  await within(paneB).findByText(/class MainB/);

  return { paneA, paneB };
}

async function selectFragment(
  user: ReturnType<typeof userEvent.setup>,
) {
  const group = screen.getByRole("group", {
    name: "Совпадающие фрагменты",
  });

  const button = within(group).getByRole("button", {
    name: /Фрагмент 1/,
  });

  await user.click(button);

  return button;
}

describe("Многофайловое сравнение работ", () => {
  beforeEach(() => {
    vi.clearAllMocks();

    vi.mocked(api.getSource).mockImplementation(
      async (_submissionId, fileId) =>
        sources[fileId ?? ""] ?? "",
    );
  });

  it("независимо переключает файлы двух работ", async () => {
    const user = userEvent.setup();

    renderPage();

    const { paneA, paneB } = await getPanes();

    await user.click(
      within(paneA).getByRole("button", {
        name: "Открыть файл src/utils/Helper.java",
      }),
    );

    expect(
      await within(paneA).findByText(/class HelperA/),
    ).toBeInTheDocument();

    expect(
      within(paneB).getByText(/class MainB/),
    ).toBeInTheDocument();

    expect(api.getSource).toHaveBeenCalledWith(
      "work-a",
      "a2",
    );

    await user.click(
      within(paneB).getByRole("button", {
        name: "Открыть файл app/utils/Helper.java",
      }),
    );

    expect(
      await within(paneB).findByText(/class HelperB/),
    ).toBeInTheDocument();

    expect(
      within(paneA).getByText(/class HelperA/),
    ).toBeInTheDocument();

    expect(api.getSource).toHaveBeenCalledWith(
      "work-b",
      "b2",
    );
  });

  it("автоматически открывает файлы выбранного совпадения", async () => {
    const user = userEvent.setup();

    renderPage();

    const { paneA, paneB } = await getPanes();

    const button = await selectFragment(user);

    expect(
      await within(paneA).findByText(/class HelperA/),
    ).toBeInTheDocument();

    expect(
      await within(paneB).findByText(/class HelperB/),
    ).toBeInTheDocument();

    await waitFor(() => {
      expect(
        paneA.querySelector(
          '[data-line="2"][data-selected="true"]',
        ),
      ).not.toBeNull();

      expect(
        paneB.querySelector(
          '[data-line="2"][data-selected="true"]',
        ),
      ).not.toBeNull();
    });

    expect(button).toHaveAttribute(
      "aria-pressed",
      "true",
    );
  });

  it("не подсвечивает совпадения в посторонних файлах", async () => {
    renderPage();

    const { paneA, paneB } = await getPanes();

    expect(
      paneA.querySelectorAll('[data-matching="true"]'),
    ).toHaveLength(0);

    expect(
      paneB.querySelectorAll('[data-matching="true"]'),
    ).toHaveLength(0);
  });

  it("сбрасывает фокус при ручном выборе другого файла", async () => {
    const user = userEvent.setup();

    renderPage();

    const { paneA, paneB } = await getPanes();

    const button = await selectFragment(user);

    await within(paneA).findByText(/class HelperA/);
    await within(paneB).findByText(/class HelperB/);

    await user.click(
      within(paneA).getByRole("button", {
        name: "Открыть файл src/Main.java",
      }),
    );

    expect(
      await within(paneA).findByText(/class MainA/),
    ).toBeInTheDocument();

    expect(
      within(paneB).getByText(/class HelperB/),
    ).toBeInTheDocument();

    expect(button).toHaveAttribute(
      "aria-pressed",
      "false",
    );

    expect(
      paneA.querySelectorAll('[data-selected="true"]'),
    ).toHaveLength(0);

    expect(
      paneB.querySelectorAll('[data-selected="true"]'),
    ).toHaveLength(0);
  });
});
