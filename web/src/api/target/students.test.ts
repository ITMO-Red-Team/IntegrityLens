
import { describe, expect, it } from "vitest";
import {
  MAX_ARCHIVE_BYTES,
  validateArchive,
} from "./students";

describe("Валидация ZIP-архива", () => {
  it("принимает непустой файл с расширением .zip", () => {
    const file = new File(["archive"], "project.zip");

    expect(validateArchive(file)).toBeNull();
  });

  it("отклоняет файл с другим расширением", () => {
    const file = new File(["class Main {}"], "Main.java");

    expect(validateArchive(file)).not.toBeNull();
  });

  it("отклоняет пустой ZIP-архив", () => {
    const file = new File([], "project.zip");

    expect(validateArchive(file)).not.toBeNull();
  });

  it("принимает архив на границе допустимого размера", () => {
    const file = new File(
      [new Uint8Array(MAX_ARCHIVE_BYTES)],
      "project.zip",
    );

    expect(validateArchive(file)).toBeNull();
  });

  it("отклоняет архив больше допустимого размера", () => {
    const file = new File(
      [new Uint8Array(MAX_ARCHIVE_BYTES + 1)],
      "project.zip",
    );

    expect(validateArchive(file)).not.toBeNull();
  });

  it("учитывает ограничение размера, полученное от API", () => {
    const file = new File(
      [new Uint8Array(101)],
      "project.zip",
    );

    expect(validateArchive(file, 100)).not.toBeNull();
    expect(validateArchive(file, 101)).toBeNull();
  });
});
