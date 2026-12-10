import { expect, test, vi } from "vitest";
import { screen, fireEvent, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import llm from "../../tests/fixtures/frontend/llm.json";
import { auth, server, requests, show } from "./test-utils";

const SECRET = "test-key-not-real-0123456789";
const [modelA] = llm.connections.items;
const llmAsked = () =>
  requests.filter((r) => r.pathname.startsWith("/api/llm"));

type Sent = { method: string; body: Record<string, unknown> };
function api(check: object = { ok: true, failure: null, status: null }) {
  const sent: Sent[] = [];
  const keep = async (request: Request) =>
    sent.push({
      method: request.method,
      body: (await request.json()) as Record<string, unknown>,
    });
  server.use(
    http.get("*/api/llm/status", () => HttpResponse.json(llm.status)),
    http.get("*/api/llm/connections", () => HttpResponse.json(llm.connections)),
    http.post("*/api/llm/check", async ({ request }) => {
      await keep(request);
      return HttpResponse.json(check);
    }),
    http.post("*/api/llm/connections", async ({ request }) => {
      await keep(request);
      return HttpResponse.json(modelA, { status: 201 });
    }),
    http.put("*/api/llm/connections/:id", async ({ request }) => {
      await keep(request);
      return HttpResponse.json(modelA);
    }),
  );
  return sent;
}
const button = (name: string) => screen.getByRole("button", { name });
const box = (name: RegExp | string) => screen.getByRole("checkbox", { name });
const type = (label: string, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
async function openNew() {
  show("/llm");
  fireEvent.click(await screen.findByRole("button", { name: "LLM 등록" }));
}
async function openEdit(name: string) {
  show("/llm");
  fireEvent.click(await screen.findByRole("button", { name: `${name} 수정` }));
}
function fill() {
  type("이름", "새 모델");
  type("base URL", "https://new.example.com/v1");
  type("모델 ID", "m1");
  type("API 키", SECRET);
}

test("an analyst sees no menu, gets the 403 screen, and nothing is asked", async () => {
  server.use(http.get("*/api/auth/me", () => HttpResponse.json(auth.analyst)));
  show("/llm");
  expect(
    await screen.findByText("이 화면을 볼 권한이 없어요"),
  ).toBeInTheDocument();
  expect(screen.queryByText("LLM 설정", { selector: "a, a *" })).toBeNull();
  expect(llmAsked()).toHaveLength(0);
});

test("status, banner, list and stage rail come from the API as text", async () => {
  api();
  show("/llm");
  expect(
    await screen.findByText("LLM 대기 작업 5개: 미설정 3개, 키 확인 필요 2개"),
  ).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "LLM 설정" })).toBeInTheDocument();
  expect(screen.getByText("••••abcd")).toBeInTheDocument();
  expect(screen.getByText("알럿 1차 판정 외 2개")).toBeInTheDocument();
  expect(document.querySelector("b")).toBeNull();
  const workers = (root: ParentNode) =>
    [...root.querySelectorAll("[data-worker]")].map((c) =>
      c.getAttribute("data-worker"),
    );
  const main = screen.getByRole("list", { name: "분석 파이프라인" });
  expect(workers(main)).toEqual(["l1_judge", "l2_branch", "l2_analyze"]);
  expect(workers(document)).toHaveLength(6);
  expect(main).toHaveTextContent(/^INPUTTicket 컨텍스트.*OUTPUT분석 결과$/);
  expect(screen.getAllByText("2개 작업 필요")).toHaveLength(2);
  expect(screen.getByText("L1 판정 워커")).toBeInTheDocument();
  expect(screen.getByText("L2 분석 워커")).toBeInTheDocument();
  expect(screen.getAllByText("연결 완료")).toHaveLength(3);
  expect(screen.getAllByText("키 확인 필요")).toHaveLength(2);
  expect(screen.getAllByText("미연결")).toHaveLength(3);
  const states = (state: string) =>
    document.querySelectorAll(`.llm-card[data-state="${state}"]`);
  expect(states("ready")).toHaveLength(3);
  expect(states("key")).toHaveLength(2);
  expect(states("missing")).toHaveLength(3);
  // Arrows reach across the workers that are not drawn.
  const edge = (name: string) =>
    document.querySelector(`[data-edge="${name}"]`);
  expect(edge("l1_judge>l2_branch")).not.toBeNull();
  expect(edge("l2_branch>l2_analyze")).not.toBeNull();
  expect(edge("l3_hunt_hypothesize>l3_hunt_verify")).not.toBeNull();
  expect(screen.getByText("위협 발견 → L2 분석")).toBeInTheDocument();
  expect(screen.getByText("이벤트 정규화")).toBeInTheDocument();
  expect(screen.queryByText(/LLM 불필요|사람 승인/)).toBeNull();
});

test("the banner leaves out a count of zero", async () => {
  api();
  server.use(
    http.get("*/api/llm/status", () =>
      HttpResponse.json({
        ...llm.status,
        slots: llm.status.slots.map((s) => ({ ...s, ready: !!s.llm_id })),
      }),
    ),
  );
  show("/llm");
  expect(
    await screen.findByText("LLM 대기 작업 3개: 미설정 3개"),
  ).toBeInTheDocument();
});

test("a missing master key is explained", async () => {
  const refused = () =>
    HttpResponse.json({ error: "llm_master_key_missing" }, { status: 503 });
  server.use(
    http.get("*/api/llm/status", refused),
    http.get("*/api/llm/connections", refused),
  );
  show("/llm");
  expect(
    await screen.findByText("LLM 설정을 쓸 수 없어요"),
  ).toBeInTheDocument();
});

test("stage boxes take only free tasks and show who holds the others", async () => {
  api();
  await openNew();
  expect(box(/^분류/)).toBeDisabled();
  expect(box(/^분류/).closest("label")).toHaveTextContent(modelA.name);
  expect(box("L1")).toBeDisabled();
  fireEvent.click(box("L3"));
  expect(box(/^가설/)).toBeChecked();
  expect(box(/^검증/)).toBeChecked();
  fireEvent.click(box(/^검증/));
  expect(box(/^가설/)).toBeChecked();
  expect((box("L3") as HTMLInputElement).indeterminate).toBe(true);
  fireEvent.click(box("L3"));
  fireEvent.click(box("L3"));
  expect(box(/^가설/)).not.toBeChecked();
});

test("saving needs a passed check, a change resets it, and the key is wiped", async () => {
  const sent = api();
  const log = vi.spyOn(console, "log");
  await openNew();
  fill();
  fireEvent.click(box("L3"));
  const key = screen.getByLabelText("API 키") as HTMLInputElement;
  expect(key.type).toBe("password");
  expect(button("저장")).toBeDisabled();
  fireEvent.click(button("연결 확인"));
  await screen.findByText("연결 확인에 성공했어요");
  expect(button("저장")).toBeEnabled();
  expect(key.value).toBe(SECRET);
  type("모델 ID", "m2");
  expect(button("저장")).toBeDisabled();
  fireEvent.click(button("연결 확인"));
  await screen.findByText("연결 확인에 성공했어요");
  fireEvent.click(button("저장"));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(key.value).toBe("");
  expect(sent.at(-1)).toEqual({
    method: "POST",
    body: {
      name: "새 모델",
      base_url: "https://new.example.com/v1",
      model: "m2",
      api_key: SECRET,
      slots: ["l3_hypothesize", "l3_verify"],
    },
  });
  expect(requests.map((r) => r.href).join(" ")).not.toContain(SECRET);
  expect(JSON.stringify(localStorage)).not.toContain(SECRET);
  expect(JSON.stringify(log.mock.calls)).not.toContain(SECRET);
  expect(document.body.innerHTML).not.toContain(SECRET);
});

test("cancel, Esc and leaving the page wipe the key", async () => {
  api();
  await openNew();
  const typed = () => {
    type("API 키", SECRET);
    return screen.getByLabelText("API 키") as HTMLInputElement;
  };
  let key = typed();
  fireEvent.click(button("취소"));
  expect(key.value).toBe("");
  fireEvent.click(button("LLM 등록"));
  key = typed();
  fireEvent(screen.getByRole("dialog"), new Event("cancel"));
  expect(key.value).toBe("");
  fireEvent.click(button("LLM 등록"));
  key = typed();
  window.dispatchEvent(new Event("pagehide"));
  expect(key.value).toBe("");
  key = typed();
  fireEvent.click(screen.getByRole("link", { name: "Ticket 정책" }));
  expect(key.value).toBe("");
});

test("a failed check shows only its kind and keeps the key", async () => {
  api({ ok: false, failure: "auth_failed", status: 401 });
  await openNew();
  fill();
  fireEvent.click(button("연결 확인"));
  expect(
    await screen.findByText("연결 확인 실패: 인증 실패 (HTTP 401)"),
  ).toBeInTheDocument();
  expect(button("저장")).toBeDisabled();
  expect(screen.getByLabelText("API 키")).toHaveValue(SECRET);
});

test("a refused save says why", async () => {
  api();
  server.use(
    http.post("*/api/llm/connections", () =>
      HttpResponse.json({ error: "llm_name_taken" }, { status: 409 }),
    ),
  );
  await openNew();
  fill();
  fireEvent.click(button("연결 확인"));
  await screen.findByText("연결 확인에 성공했어요");
  fireEvent.click(button("저장"));
  expect(
    await screen.findByText("같은 이름의 LLM이 있어요."),
  ).toBeInTheDocument();
});

test("rename and unassign save without a check; the key is sent only when changed", async () => {
  const sent = api();
  await openEdit("모델 B");
  expect(screen.queryByLabelText("API 키")).toBeNull();
  type("이름", "모델 B2");
  fireEvent.click(box(/^보고서/));
  expect(button("저장")).toBeEnabled();
  fireEvent.click(button("저장"));
  await waitFor(() => expect(sent).toHaveLength(1));
  expect(sent[0].method).toBe("PUT");
  expect(sent[0].body).not.toHaveProperty("api_key");
  expect(sent[0].body.slots).toEqual(["l2_investigate"]);
});

test("adding a task or a new key needs a check that reuses the stored connection", async () => {
  const sent = api();
  await openEdit("모델 B");
  fireEvent.click(box(/^가설/));
  expect(button("저장")).toBeDisabled();
  fireEvent.click(button("연결 확인"));
  await screen.findByText("연결 확인에 성공했어요");
  expect(sent[0].body.llm_id).toBe("llm-b");
  fireEvent.click(button("변경"));
  type("API 키", SECRET);
  expect(button("저장")).toBeDisabled();
});

test("a provider preset only fills the address", async () => {
  api();
  await openNew();
  fireEvent.change(screen.getByLabelText("제공업체"), {
    target: { value: "mistral" },
  });
  expect(screen.getByLabelText("base URL")).toHaveValue(
    "https://api.mistral.ai/v1",
  );
});

test("a connected LLM cannot be deleted; a free one is deleted after a yes", async () => {
  api();
  let deleted = 0;
  server.use(
    http.delete("*/api/llm/connections/llm-c", () => {
      deleted += 1;
      return new HttpResponse(null, { status: 204 });
    }),
  );
  const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
  show("/llm");
  fireEvent.click(await screen.findByRole("button", { name: "모델 B 삭제" }));
  expect(
    screen.getByText("연결된 작업이 있어 삭제할 수 없어요"),
  ).toBeInTheDocument();
  expect(confirm).not.toHaveBeenCalled();
  fireEvent.click(button("모델 C 삭제"));
  await waitFor(() => expect(deleted).toBe(1));
});

test("a saved connection updates the banner and the pipeline", async () => {
  api();
  let saved = false;
  const all = {
    ...llm.status,
    slots: llm.status.slots.map((s) => ({
      ...s,
      llm_id: "llm-a",
      ready: true,
    })),
    missing: [],
  };
  server.use(
    http.get("*/api/llm/status", () =>
      HttpResponse.json(saved ? all : llm.status),
    ),
    http.post("*/api/llm/connections", () => {
      saved = true;
      return HttpResponse.json(modelA, { status: 201 });
    }),
  );
  await openNew();
  fill();
  fireEvent.click(box("L3"));
  fireEvent.click(button("연결 확인"));
  await screen.findByText("연결 확인에 성공했어요");
  fireEvent.click(button("저장"));
  await waitFor(() => expect(screen.queryByText(/LLM 대기 작업/)).toBeNull());
  expect(
    document.querySelectorAll('.llm-card:not([data-state="ready"])'),
  ).toHaveLength(0);
});

test("a failed check shows the provider message as plain text", async () => {
  api({
    ok: false,
    failure: "http_error",
    status: 400,
    message: "<b>bad request</b>",
  });
  await openNew();
  fill();
  fireEvent.click(button("연결 확인"));
  expect(
    await screen.findByText(
      "연결 확인 실패: 서버 오류 (HTTP 400): <b>bad request</b>",
    ),
  ).toBeInTheDocument();
});

test("a refused save shows the provider message", async () => {
  api();
  server.use(
    http.post("*/api/llm/connections", () =>
      HttpResponse.json(
        {
          error: "llm_check_failed",
          failure: "auth_failed",
          status: 401,
          message: "key not valid",
        },
        { status: 422 },
      ),
    ),
  );
  await openNew();
  fill();
  fireEvent.click(button("연결 확인"));
  await screen.findByText("연결 확인에 성공했어요");
  fireEvent.click(button("저장"));
  expect(
    await screen.findByText(
      "연결 확인 실패: 인증 실패 (HTTP 401): key not valid",
    ),
  ).toBeInTheDocument();
});
