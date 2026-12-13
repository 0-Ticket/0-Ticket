import sample from "../../../tests/fixtures/frontend/incident_graph_entities.json";
import roles from "../../../tests/fixtures/frontend/incident_graph_roles.json";
import type { IncidentDetail } from "../api/generated/IncidentDetail";

// Test helper: a response built from the hand-made sample, with the incident's entity list derived from it.
export function graphDetail(
  override: Partial<IncidentDetail> = {},
  source: Pick<
    typeof sample,
    "tickets" | "alerts" | "entity_criticality"
  > = sample,
): IncidentDetail {
  const tickets = structuredClone(source.tickets);
  const alerts = structuredClone(source.alerts).map((a) => ({
    flow: null,
    direction: "unknown",
    direction_confirmed: false,
    ...a,
  }));
  const entities = new Map(
    [...tickets, ...alerts]
      .flatMap((item) => item.entities)
      .map((e) => [JSON.stringify([e.type, e.value]), e]),
  );
  return {
    incident: {
      id: "inc_01a19f93-1266-7000-8000-000000000001",
      title: "샘플 Incident",
      status: "awaiting_review",
      severity: 5,
      assessed_severity: 5,
      ticket_ids: tickets.map((t) => t.id),
      entities: [...entities.values()],
    },
    tickets,
    alerts,
    attacker_entities: [],
    artifacts: [],
    proposals: [],
    ticket_graphs: [],
    entity_criticality: source.entity_criticality,
    seed_source: null,
    ...override,
  } as unknown as IncidentDetail;
}

// The small sample whose entities carry several roles, or none (#427).
export const rolesDetail = () => graphDetail({}, roles as never);
