import { zipFile } from "../test/archive";

import {
  describe,
  expect,
  it,
} from "vitest";

import {
  getSubmissionForm,
  submitArchive,
} from "../api/target/students";

import {
  openMockStudentAttempt,
} from "./student-handlers";

import { MOCK_IDS } from "./target-fixtures";

function archiveFile(name = "Solution.zip") {
  return zipFile(
    ["public class Solution {}\n"],
    name,
  );
}

describe("Моки студенческой сдачи", () => {
  it("принимает ZIP-архив и закрывает попытку", async () => {
    const token = MOCK_IDS.empty;

    const before = await getSubmissionForm(token);

    expect(before.canSubmit).toBe(true);
    expect(before.currentSubmission).toBeNull();

    const receipt = await submitArchive(
      token,
      archiveFile(),
    );

    expect(receipt.submissionId).toBeTruthy();

    const after = await getSubmissionForm(token);

    expect(after.canSubmit).toBe(false);
    expect(after.currentSubmission).toEqual(receipt);
  });

  it("отклоняет повторную сдачу без сброса", async () => {
    const token = MOCK_IDS.empty;

    await submitArchive(token, archiveFile());

    await expect(
      submitArchive(token, archiveFile()),
    ).rejects.toMatchObject({
      status: 409,
      code: "SUBMISSION_ALREADY_ACCEPTED",
    });
  });

  it("разрешает повторную сдачу после открытия попытки", async () => {
    const token = MOCK_IDS.empty;

    const first = await submitArchive(
      token,
      archiveFile(),
    );

    openMockStudentAttempt(token);

    const reopened = await getSubmissionForm(token);

    expect(reopened.canSubmit).toBe(true);
    expect(reopened.currentSubmission).toEqual(first);

    const second = await submitArchive(
      token,
      archiveFile("Second.zip"),
    );

    expect(second.submissionId).not.toBe(
      first.submissionId,
    );

    const closed = await getSubmissionForm(token);

    expect(closed.canSubmit).toBe(false);
    expect(closed.currentSubmission).toEqual(second);
  });
});
