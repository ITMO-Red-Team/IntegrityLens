import { describe, expect, it } from "vitest";
import { toggleSourceId } from "./sourceSelection";

describe("Лимит заданий-источников", () => {
  it("не добавляет четвёртый источник и позволяет заменить выбранный", () => {
    const ids = ["a", "b", "c"];
    expect(toggleSourceId(ids, "d")).toEqual(ids);
    expect(toggleSourceId(toggleSourceId(ids, "b"), "d")).toEqual(["a", "c", "d"]);
    expect(ids).toEqual(["a", "b", "c"]);
  });
});
