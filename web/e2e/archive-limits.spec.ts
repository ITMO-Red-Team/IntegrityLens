import { expect, test, type APIRequestContext, type APIResponse } from "@playwright/test";
import { strToU8, zipSync } from "fflate";

async function login(api: APIRequestContext, role: "student" | "teacher") {
  const credentials = { email: `${role}-${crypto.randomUUID()}@example.org`, password: crypto.randomUUID() };
  const registration = await api.post("/api/auth/register", {
    data: { ...credentials, role, fullName: `Archive test ${role}` },
  });
  expect(registration.status()).toBe(201);
  expect((await api.post("/api/auth/login", { data: credentials })).status()).toBe(200);
}

async function rejected(response: APIResponse, code: string, status = 422) {
  const body = await response.text();
  expect(response.status(), body).toBe(status);
  expect(JSON.parse(body).code).toBe(code);
}

test("archive limits, source limits and Java analysis", async ({ page, browser, baseURL }) => {
  const teacher = page.request;
  await login(teacher, "teacher");
  const create = (title: string, sourceAssignmentIds: string[] = []) =>
    teacher.post("/api/assignments", { data: { title, sourceAssignmentIds } });
  const ids: string[] = [];
  for (let i = 0; i < 4; i++) {
    const response = await create("Source " + i);
    expect(response.status()).toBe(201);
    ids.push((await response.json()).id);
  }
  await page.goto("/assignments/new");
  const checkbox = (i: number) => page.getByRole("checkbox", { name: new RegExp("Source " + i) });
  for (let i = 0; i < 3; i++) await checkbox(i).check();
  await expect(checkbox(3)).toBeDisabled();
  await rejected(await create("Four", ids), "SOURCE_LIMIT_EXCEEDED");
  const three = ids.slice(0, 3);
  const response = await create("Three", three);
  expect(response.status()).toBe(201);
  const { id, submissionUrl } = await response.json();
  const assignment = "/api/assignments/" + id;
  await rejected(await teacher.put(assignment + "/sources", {
    data: { sourceAssignmentIds: ids },
  }), "SOURCE_LIMIT_EXCEEDED");
  expect((await (await teacher.get(assignment)).json()).sourceAssignmentIds.sort()).toEqual(three.sort());

  const url = "/api/submit/" + submissionUrl.split("/").pop();
  const valid = strToU8("sealed interface Shape permits Circle {} record Circle(int radius) implements Shape {}");
  const archive = (files: Record<string, Uint8Array>) => Buffer.from(zipSync(files));
  const examples = [
    valid,
    strToU8("class Main { static int f(int n) { return switch(n) { case 0 -> 1; default -> n; }; } }"),
    strToU8("class Main { int f(Object o) { return switch(o) { case String s -> s.length(); default -> 0; }; } }"),
    strToU8("class Broken { void f( {"),
    strToU8("record Point(int x, int y) {} class Main { int f(Object o) { if (o instanceof Point(int x, int y)) return x+y; return 0; } }"),
  ];
  const submissions: string[] = [];
  for (const [i, source] of examples.entries()) {
    const context = await browser.newContext({ baseURL });
    try {
      const student = context.request;
      await login(student, "student");
      const send = (buffer: Buffer) => student.post(url, {
        multipart: { file: { name: "work.zip", mimeType: "application/zip", buffer } },
      });
      if (i === 0) {
        const form = await context.newPage();
        await form.goto(submissionUrl);
        await expect(form.getByText(/Java 17/).first()).toBeVisible();
        const { limits } = await (await student.get(url)).json();
        expect(limits.javaVersion).toBe(17);
        expect(limits).toMatchObject({
          maxArchiveSizeBytes: 10_000_000, maxUncompressedSizeBytes: 100_000_000,
          maxFileSizeBytes: 5_000_000, maxEntries: 1000, maxDepth: 20,
        });
        const cases: [string, Buffer][] = [
          ["INVALID_ARCHIVE", Buffer.from("bad zip")],
          ["EMPTY_ARCHIVE", archive({ "Empty.java": new Uint8Array() })],
          ["INVALID_ARCHIVE_CONTENT", archive({ "Readme.txt": valid })],
          ["INVALID_UTF8", archive({ "Bad.java": Uint8Array.of(255) })],
          ["ARCHIVE_LIMIT_EXCEEDED", archive({ ["a/".repeat(limits.maxDepth + 1) + "A.java"]: valid })],
          ["ARCHIVE_LIMIT_EXCEEDED", archive({ "Large.java": new Uint8Array(limits.maxFileSizeBytes + 1).fill(32) })],
          ["ARCHIVE_LIMIT_EXCEEDED", archive(Object.fromEntries(
            Array.from({ length: limits.maxEntries + 1 }, (_, n) => [n + ".java", valid]),
          ))],
        ];
        for (const [code, buffer] of cases) await rejected(await send(buffer), code);
        const large = new Uint8Array(limits.maxFileSizeBytes).fill(32);
        large.set(valid);
        const total = Object.fromEntries(Array.from({ length: 20 }, (_, n) => [n + ".java", large]));
        await rejected(await send(archive({ ...total, "Extra.java": valid })), "ARCHIVE_LIMIT_EXCEEDED");
        await rejected(await send(Buffer.alloc(limits.maxArchiveSizeBytes + 1)), "ARCHIVE_TOO_LARGE", 413);
        expect((await (await student.get(url)).json()).canSubmit).toBe(true);
      }
      const zip = archive({ "src/Main.java": source, "Helper.java": strToU8("class Helper { int square(int x) { return x * x; } }") });
      const accepted = await send(zip);
      expect(accepted.status()).toBe(201);
      submissions.push((await accepted.json()).submissionId);
      if (i === 0) await rejected(await send(zip), "SUBMISSION_ALREADY_ACCEPTED", 409);
    } finally {
      await context.close();
    }
  }
  const results = async () => {
    const { items } = await (await teacher.get(assignment + "/submissions")).json();
    return submissions.map(key => items.find((row: { submissionId: string }) => row.submissionId === key)?.similarity);
  };
  await expect.poll(async () => (await results()).every(s => s && s.status !== "pending"), { timeout: 90000 }).toBe(true);
  const scores = await results();
  console.log("Java 17, switch, pattern switch, malformed, record pattern:", scores.map(s => s.status));
  expect(scores[0].status).toBe("ok");
  expect(scores[1].status).toBe("ok");
  for (const i of [2, 4]) expect(["ok", "failed"]).toContain(scores[i].status);
  expect(scores[3].status).toBe("failed");
  expect(JSON.stringify(scores[3])).toContain("NOT_PARSED");
  expect(JSON.stringify(scores[3])).toContain("src/Main.java");
});
