import { expect, test, vi } from "vitest";
import { screen, fireEvent, waitFor, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import sample from "../../tests/fixtures/frontend/notify.json";
import type { NotifySettings } from "./api/generated/NotifySettings";
import type { NotifyWebhookList } from "./api/generated/NotifyWebhookList";
import type { NotifyRuleList } from "./api/generated/NotifyRuleList";
import type { NotifyFailures } from "./api/generated/NotifyFailures";
import { auth, server, requests, show } from "./test-utils";

const settings: NotifySettings = {
  ...sample.settings,
  limits: sample.settings.limits.map((l) => ({
    ...l,
    key: l.key as NotifySettings["limits"][number]["key"],
  })),
};
const webhooks: NotifyWebhookList = sample.webhooks;
const rules: NotifyRuleList = {
  items: sample.rules.items.map((r, i) => ({
    ...r,
    kind: (["incident_awaiting_review", "incident_held", "l3_threat"] as const)[
      i
    ],
  })),
};
const failures: NotifyFailures = sample.failures;
const SECRET = "https://hooks.slack.com/services/FAKE/TEST/not-a-real-secret";
const type = (label: string, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
function api(permissions = ["notify.read", "notify.update"]) {
  const sent: {
    path: string;
    method: string;
    body: Record<string, unknown>;
  }[] = [];
  server.use(
    http.get("*/api/auth/me", () =>
      HttpResponse.json({ ...auth.admin, permissions }),
    ),
  );
  for (const [name, data] of Object.entries({
    settings,
    webhooks,
    rules,
    failures,
  }))
    server.use(http.get(`*/api/notify/${name}`, () => HttpResponse.json(data)));
  for (const method of [http.post, http.put, http.delete])
    server.use(
      method("*/api/notify/*", async ({ request }) => {
        sent.push({
          path: new URL(request.url).pathname,
          method: request.method,
          body:
            request.method === "DELETE"
              ? {}
              : ((await request.json()) as Record<string, unknown>),
        });
        return request.method === "DELETE"
          ? new HttpResponse(null, { status: 204 })
          : HttpResponse.json(webhooks.items[0]);
      }),
    );
  return sent;
}
async function open() {
  show("/notify");
  await screen.findByRole("button", { name: "웹훅 추가" });
}
async function add() {
  await open();
  fireEvent.click(screen.getByRole("button", { name: "웹훅 추가" }));
  type("이름", "가짜 추가");
  type("웹훅 URL", SECRET);
}

test("no read permission dims menu, denies direct route and makes no notify request", async () => {
  api([]);
  show("/notify");
  await screen.findByText("이 화면을 볼 권한이 없어요");
  expect(screen.queryByRole("link", { name: "알림 설정" })).toBeNull();
  expect(
    screen.getByText("알림 설정", { selector: ".nav-disabled" }),
  ).toHaveAttribute("aria-disabled", "true");
  expect(
    requests.filter((r) => r.pathname.startsWith("/api/notify")),
  ).toHaveLength(0);
});
test("read only shows data as text, failures and disables every change", async () => {
  api(["notify.read"]);
  await open();
  expect(screen.getByText("읽기 전용이에요")).toBeInTheDocument();
  expect(screen.getByText("••••TEST")).toBeInTheDocument();
  expect(
    screen.getByText("실패 2건 · expired · 알림 만료", { exact: false }),
  ).toBeInTheDocument();
  expect(screen.getAllByText("<b>가짜 웹훅</b>").length).toBeGreaterThan(0);
  expect(document.querySelector("b")).toBeNull();
  for (const el of screen
    .getAllByRole("button")
    .filter((el) => el.closest("main")))
    expect(el).toBeDisabled();
  expect(
    screen.getAllByRole("combobox").every((el) => el.matches(":disabled")),
  ).toBe(true);
});
test("missing master key hides remaining screen", async () => {
  api();
  server.use(
    http.get("*/api/notify/settings", () =>
      HttpResponse.json(
        { error: "notify_master_key_missing" },
        { status: 503 },
      ),
    ),
  );
  show("/notify");
  await screen.findByText("알림 설정을 쓸 수 없어요");
  expect(screen.queryByRole("button", { name: "웹훅 추가" })).toBeNull();
});
test("L3 has no severity field and sends none; enabled needs webhook", async () => {
  const sent = api();
  await open();
  const row = within(screen.getByRole("group", { name: "L3 위협 확인" }));
  expect(row.queryByLabelText(/심각도/)).toBeNull();
  fireEvent.click(row.getByLabelText("켜기"));
  fireEvent.click(row.getByRole("button", { name: "이벤트 저장" }));
  expect(row.getByText("켜려면 웹훅을 선택해 주세요.")).toBeInTheDocument();
  expect(sent).toHaveLength(0);
  fireEvent.change(row.getByLabelText("보낼 웹훅"), {
    target: { value: "wh-test" },
  });
  fireEvent.click(row.getByRole("button", { name: "이벤트 저장" }));
  await waitFor(() => expect(sent).toHaveLength(1));
  expect(sent[0].body).toEqual({ enabled: true, webhook_id: "wh-test" });
});
test("settings validates bounds and retry order then sends all seven values in seconds", async () => {
  const sent = api();
  await open();
  type("최대 시도 (회)", "99");
  fireEvent.click(screen.getByRole("button", { name: "운영 값 저장" }));
  expect(
    screen.getByText("허용 범위 안의 정수를 입력해 주세요."),
  ).toBeInTheDocument();
  expect(sent).toHaveLength(0);
  type("최대 시도 (회)", "3");
  type("첫 재시도 대기 (초)", "50");
  type("재시도 대기 최대 (초)", "10");
  fireEvent.click(screen.getByRole("button", { name: "운영 값 저장" }));
  expect(
    screen.getByText("첫 재시도 대기는 재시도 대기 최대 이하여야 해요."),
  ).toBeInTheDocument();
  expect(sent).toHaveLength(0);
  type("첫 재시도 대기 (초)", "5");
  type("재시도 대기 최대 (초)", "300");
  type("알림 만료 (분)", "30");
  fireEvent.click(screen.getByRole("button", { name: "운영 값 저장" }));
  await waitFor(() => expect(sent).toHaveLength(1));
  expect(Object.keys(sent[0].body)).toHaveLength(8);
  expect(sent[0].body.expire_seconds).toBe(1800);
});
test("create sends URL only in body and wipes on success", async () => {
  const sent = api();
  const log = vi.spyOn(console, "log");
  await add();
  const input = screen.getByLabelText("웹훅 URL") as HTMLInputElement;
  expect(input.type).toBe("password");
  fireEvent.click(screen.getByRole("button", { name: "웹훅 저장" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(input.value).toBe("");
  expect(sent[0].body).toEqual({ name: "가짜 추가", url: SECRET });
  expect(JSON.stringify(requests)).not.toContain(SECRET);
  expect(JSON.stringify(localStorage)).not.toContain(SECRET);
  expect(JSON.stringify(log.mock.calls)).not.toContain(SECRET);
  expect(document.body.innerHTML).not.toContain(SECRET);
});
test.each(["취소", "cancel", "pagehide", "navigate"])(
  "%s wipes secret",
  async (how) => {
    api();
    await add();
    const input = screen.getByLabelText("웹훅 URL") as HTMLInputElement;
    if (how === "취소")
      fireEvent.click(screen.getByRole("button", { name: how }));
    else if (how === "cancel")
      fireEvent(screen.getByRole("dialog"), new Event("cancel"));
    else if (how === "pagehide") window.dispatchEvent(new Event("pagehide"));
    else fireEvent.click(screen.getByRole("link", { name: "설정" }));
    expect(input.value).toBe("");
  },
);
test.each([
  ["notify_name_taken", "같은 이름의 웹훅이 있어요."],
  ["notify_url_not_allowed", "Slack 수신 웹훅 주소를 입력해 주세요."],
])("%s is safe and preserves input on failure", async (error, message) => {
  api();
  server.use(
    http.post("*/api/notify/webhooks", () =>
      HttpResponse.json(
        { error, url: SECRET, message: SECRET },
        { status: 422 },
      ),
    ),
  );
  await add();
  fireEvent.click(screen.getByRole("button", { name: "웹훅 저장" }));
  await screen.findByText(message);
  expect(screen.getByLabelText("웹훅 URL")).toHaveValue(SECRET);
  expect(screen.getByRole("alert")).not.toHaveTextContent(SECRET);
});
test("delete conflict names known kinds only", async () => {
  api();
  vi.spyOn(window, "confirm").mockReturnValue(true);
  server.use(
    http.delete("*/api/notify/webhooks/:id", () =>
      HttpResponse.json(
        { error: "notify_webhook_in_use", kinds: ["l3_threat", SECRET] },
        { status: 409 },
      ),
    ),
  );
  await open();
  fireEvent.click(
    screen.getByRole("button", { name: "<b>가짜 웹훅</b> 삭제" }),
  );
  await screen.findByText(/사용 중인 이벤트: L3 위협 확인/);
  expect(screen.getByRole("alert")).not.toHaveTextContent(SECRET);
});
test("server settings fields appear next to corresponding input", async () => {
  api();
  server.use(
    http.put("*/api/notify/settings", () =>
      HttpResponse.json(
        { error: "notify_value_out_of_range", fields: ["max_attempts"] },
        { status: 422 },
      ),
    ),
  );
  await open();
  fireEvent.click(screen.getByRole("button", { name: "운영 값 저장" }));
  await waitFor(() =>
    expect(screen.getByLabelText("최대 시도 (회)")).toHaveAttribute(
      "aria-invalid",
      "true",
    ),
  );
});

test("rename omits URL, replacement sends URL and deletion refreshes", async () => {
  const sent = api();
  vi.spyOn(window, "confirm").mockReturnValue(true);
  await open();
  const edit = () =>
    fireEvent.click(
      screen.getByRole("button", { name: "<b>가짜 웹훅</b> 수정" }),
    );
  edit();
  expect(screen.queryByLabelText("웹훅 URL")).toBeNull();
  type("이름", "가짜 이름 변경");
  fireEvent.click(screen.getByRole("button", { name: "웹훅 저장" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(sent[0].body).toEqual({ name: "가짜 이름 변경" });
  edit();
  fireEvent.click(screen.getByRole("button", { name: "URL 교체" }));
  type("웹훅 URL", SECRET);
  fireEvent.click(screen.getByRole("button", { name: "웹훅 저장" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(sent[1].body.url).toBe(SECRET);
  fireEvent.click(
    screen.getByRole("button", { name: "<b>가짜 웹훅</b> 삭제" }),
  );
  await waitFor(() => expect(sent).toHaveLength(3));
  expect(sent[2].method).toBe("DELETE");
  await waitFor(() =>
    expect(
      requests.filter((r) => r.pathname === "/api/notify/settings").length,
    ).toBeGreaterThan(1),
  );
});
test("empty data and unopenable hints are explained", async () => {
  api();
  server.use(
    http.get("*/api/notify/webhooks", () => HttpResponse.json({ items: [] })),
    http.get("*/api/notify/failures", () =>
      HttpResponse.json({
        failed: 0,
        last_error: null,
        last_failed_at: null,
        by_webhook: [],
      }),
    ),
  );
  await open();
  expect(screen.getByText("등록한 웹훅이 없어요.")).toBeInTheDocument();
  expect(screen.getByText("전체 실패 0건")).toBeInTheDocument();
});
test("missing hint says key cannot be opened", async () => {
  api();
  server.use(
    http.get("*/api/notify/webhooks", () =>
      HttpResponse.json({ items: [{ ...webhooks.items[0], url_hint: null }] }),
    ),
  );
  await open();
  expect(screen.getByText("키를 풀 수 없음")).toBeInTheDocument();
});
test("invalid URL is blocked before request and server webhook-required is explained", async () => {
  const sent = api();
  await add();
  type("웹훅 URL", "https://example.com/fake");
  fireEvent.click(screen.getByRole("button", { name: "웹훅 저장" }));
  await screen.findByText("Slack 수신 웹훅 주소를 입력해 주세요.");
  expect(sent).toHaveLength(0);
  fireEvent.click(screen.getByRole("button", { name: "취소" }));
  server.use(
    http.put("*/api/notify/rules/:kind", () =>
      HttpResponse.json({ error: "notify_webhook_required" }, { status: 422 }),
    ),
  );
  const row = within(screen.getByRole("group", { name: "분석 보류" }));
  fireEvent.click(row.getByRole("button", { name: "이벤트 저장" }));
  await row.findByText("켜려면 웹훅을 선택해 주세요.");
});

test("secret is absent from query and mutation caches while typing, after failure and success", async () => {
  const { render } = await import("@testing-library/react");
  const { QueryClientProvider } = await import("@tanstack/react-query");
  const { MemoryRouter } = await import("react-router");
  const { createQueryClient } = await import("./api/query-client");
  const { default: App } = await import("./App");
  api();
  const client = createQueryClient();
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={["/notify"]}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  fireEvent.click(await screen.findByRole("button", { name: "웹훅 추가" }));
  type("이름", "가짜 추가");
  type("웹훅 URL", SECRET);
  const check = () => {
    expect(
      JSON.stringify(
        client
          .getQueryCache()
          .getAll()
          .map((q) => q.state),
      ),
    ).not.toContain(SECRET);
    expect(client.getMutationCache().getAll()).toHaveLength(0);
    // React's props/state slots must not contain the secret either.
    const input = screen.queryByLabelText("웹훅 URL");
    if (input) {
      const props = Object.entries(input).filter(([k]) =>
        k.startsWith("__reactProps"),
      );
      expect(JSON.stringify(props)).not.toContain(SECRET);
      type Hook = { queue?: unknown; memoizedState: unknown; next?: Hook };
      type Fiber = { memoizedState?: Hook; return?: Fiber };
      let fiber = Object.entries(input).find(([key]) =>
        key.startsWith("__reactFiber"),
      )?.[1] as Fiber | undefined;
      while (fiber) {
        let hook = fiber.memoizedState;
        while (hook && typeof hook === "object" && "memoizedState" in hook) {
          if (hook.queue)
            expect(JSON.stringify(hook.memoizedState)).not.toContain(SECRET);
          hook = hook.next;
        }
        fiber = fiber.return;
      }
    }
  };
  check();
  server.use(
    http.post("*/api/notify/webhooks", () =>
      HttpResponse.json(
        { error: "notify_name_taken", message: SECRET },
        { status: 409 },
      ),
    ),
  );
  fireEvent.click(screen.getByRole("button", { name: "웹훅 저장" }));
  await screen.findByText("같은 이름의 웹훅이 있어요.");
  check();
  server.use(
    http.post("*/api/notify/webhooks", () =>
      HttpResponse.json(webhooks.items[0], { status: 201 }),
    ),
  );
  fireEvent.click(screen.getByRole("button", { name: "웹훅 저장" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  check();
});

test("ordinary rule saves severity and webhook using the generated request shape", async () => {
  const sent = api();
  await open();
  const row = within(screen.getByRole("group", { name: "Incident 승인 대기" }));
  fireEvent.click(row.getByLabelText("켜기"));
  fireEvent.change(row.getByLabelText("심각도 하한"), {
    target: { value: "4" },
  });
  fireEvent.change(row.getByLabelText("보낼 웹훅"), {
    target: { value: "wh-test" },
  });
  fireEvent.click(row.getByRole("button", { name: "이벤트 저장" }));
  await waitFor(() => expect(sent).toHaveLength(1));
  expect(sent[0]).toEqual({
    path: "/api/notify/rules/incident_awaiting_review",
    method: "PUT",
    body: { enabled: true, min_severity: 4, webhook_id: "wh-test" },
  });
});
test("read error uses the existing retry screen and unknown metadata is not echoed", async () => {
  api();
  server.use(
    http.get("*/api/notify/settings", () =>
      HttpResponse.json({ error: "db_unavailable" }, { status: 503 }),
    ),
  );
  show("/notify");
  await screen.findByText("서버에 일시적으로 연결할 수 없어요");
  server.use(
    http.get("*/api/notify/settings", () => HttpResponse.json(settings)),
    http.get("*/api/notify/failures", () =>
      HttpResponse.json({ ...failures, last_error: SECRET }),
    ),
  );
  fireEvent.click(screen.getByRole("button", { name: "다시 시도" }));
  await screen.findByRole("button", { name: "웹훅 추가" });
  expect(screen.getByText("마지막 오류: 알 수 없는 오류")).toBeInTheDocument();
  expect(document.body.innerHTML).not.toContain(SECRET);
});

test("settings URL rejection explains the screen address and preserves the input", async () => {
  const { default: error } =
    await import("../../tests/fixtures/frontend/notify-settings-url-error.json");
  api();
  server.use(
    http.put("*/api/notify/settings", () =>
      HttpResponse.json(error, { status: 422 }),
    ),
  );
  await open();
  type("화면 주소", "invalid-screen-address");
  fireEvent.click(screen.getByRole("button", { name: "운영 값 저장" }));
  await screen.findByText(
    "화면 주소를 확인해 주세요. http 또는 https 주소를 입력해 주세요.",
  );
  expect(screen.getByLabelText("화면 주소")).toHaveValue(
    "invalid-screen-address",
  );
  expect(
    screen.queryByText("Slack 수신 웹훅 주소를 입력해 주세요."),
  ).toBeNull();
});
