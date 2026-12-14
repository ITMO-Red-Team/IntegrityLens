
import {
  render,
  screen,
} from "@testing-library/react";

import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { ArchiveTree } from "./ArchiveTree";

const files = [
  {
    fileId: "a",
    relativePath: "src/Main.java",
    sizeBytes: 12,
  },
  {
    fileId: "b",
    relativePath: "test/Main.java",
    sizeBytes: 8,
  },
  {
    fileId: "c",
    relativePath: "src/utils/Helper.java",
    sizeBytes: 24,
  },
];

describe("Дерево файлов ZIP-архива", () => {
  it("отображает вложенные каталоги", () => {
    render(
      <ArchiveTree
        label="Дерево"
        files={files}
        onSelect={vi.fn()}
      />,
    );

    expect(
      screen.getByText("src/"),
    ).toBeInTheDocument();

    expect(
      screen.getByText("utils/"),
    ).toBeInTheDocument();

    expect(
      screen.getByText("Helper.java"),
    ).toBeInTheDocument();
  });

  it("отображает пустые каталоги", () => {
    render(
      <ArchiveTree
        label="Дерево"
        files={files}
        emptyDirectories={["empty/nested"]}
        onSelect={vi.fn()}
      />,
    );

    expect(
      screen.getByText("empty/"),
    ).toBeInTheDocument();

    expect(
      screen.getByText("nested/"),
    ).toBeInTheDocument();

    expect(
      screen.getByText("Пустой каталог"),
    ).toBeInTheDocument();
  });

  it("выбирает одноимённые файлы по идентификатору", async () => {
    const onSelect = vi.fn();

    render(
      <ArchiveTree
        label="Дерево"
        files={files}
        selected="a"
        onSelect={onSelect}
      />,
    );

    await userEvent.click(
      screen.getByRole("button", {
        name: "Открыть файл test/Main.java",
      }),
    );

    expect(onSelect).toHaveBeenCalledWith("b");
  });

  it("отмечает текущий выбранный файл", () => {
    render(
      <ArchiveTree
        label="Дерево"
        files={files}
        selected="a"
        onSelect={vi.fn()}
      />,
    );

    expect(
      screen.getByRole("button", {
        name: "Открыть файл src/Main.java",
      }),
    ).toHaveAttribute("aria-pressed", "true");

    expect(
      screen.getByRole("button", {
        name: "Открыть файл test/Main.java",
      }),
    ).toHaveAttribute("aria-pressed", "false");
  });

  it("обрабатывает отсутствие файлов", () => {
    render(
      <ArchiveTree
        label="Дерево"
        files={[]}
        onSelect={vi.fn()}
      />,
    );

    expect(
      screen.getByText("Файлы отсутствуют."),
    ).toBeInTheDocument();
  });
});
