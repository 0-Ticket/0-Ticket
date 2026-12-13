import { expect, test } from "vitest";
import { render, screen, fireEvent, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import sample from "../../../tests/fixtures/frontend/incident_attacker_side.json";
import { graphDetail } from "./graph-sample";
import { EntityTable } from "./entity-table";
import type { IncidentDetail } from "../api/generated/IncidentDetail";

test("side column shows trusted, weak and unknown; attacker-only chip filters and toggles off", () => {
  const detail = graphDetail({
    attacker_entities:
      sample.attacker_entities as IncidentDetail["attacker_entities"],
  });
  detail.incident.entities = sample.alerts[0]
    .entities as IncidentDetail["incident"]["entities"];
  render(
    <MemoryRouter>
      <EntityTable detail={detail} />
    </MemoryRouter>,
  );
  const table = screen.getByRole("table", { name: "엔티티 표" });
  expect(
    within(table).getByRole("button", { name: "측 정렬" }),
  ).toBeInTheDocument();
  expect(within(table).getByText("공격자 측")).toBeInTheDocument();
  expect(within(table).getByText("공격자 측·근거 약함")).toBeInTheDocument();
  expect(within(table).getAllByRole("row")[1]).toHaveTextContent(
    "203.0.113.50",
  );
  fireEvent.click(screen.getByRole("button", { name: "공격자 측만" }));
  expect(within(table).getAllByRole("row")).toHaveLength(3);
  expect(within(table).queryByText("192.0.2.10")).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: /공격자 측만/ }));
  expect(within(table).getAllByRole("row")).toHaveLength(4);
});
