import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import { ArchiveTree } from "./ArchiveTree";

it("показывает вложенные и пустые каталоги, выбирает файл по идентификатору", async () => {
  const select = vi.fn();
  render(<ArchiveTree label="Дерево" files={[
    { fileId: "a", relativePath: "src/Main.java", sizeBytes: 12 },
    { fileId: "b", relativePath: "test/Main.java", sizeBytes: 8 },
  ]} emptyDirectories={["empty/nested"]} selected="a" onSelect={select} />);
  expect(screen.getByText("nested/")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Открыть файл src/Main.java" })).toHaveAttribute("aria-pressed", "true");
  await userEvent.click(screen.getByRole("button", { name: "Открыть файл test/Main.java" }));
  expect(select).toHaveBeenCalledWith("b");
});
