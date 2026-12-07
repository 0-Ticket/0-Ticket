// Display names only; which tasks and workers exist, and their order, come from the API.
const tasks: Record<string, string> = {
  l1_alert_triage: "알럿 1차 판정",
  l1_ticket_judgment: "Ticket 판정",
  l2_classify: "분류",
  l2_investigate: "조사",
  l2_report: "보고서",
  l3_hypothesize: "가설",
  l3_verify: "검증",
  norm_event: "이벤트 정규화",
};
const workers: Record<string, string> = {
  normalize: "정규화",
  ticketing: "Ticket 생성",
  l1_judge: "L1 판정",
  l2_ticket_index: "Ticket 색인",
  l2_branch: "L2 분류",
  l2_analyze: "L2 분석",
  case_index: "Case 색인",
  l3_hunt_hypothesize: "L3 가설 생성",
  l3_hunt_verify: "L3 가설 검증",
  event_llm: "룰 기반 정규화 실패 시 LLM 기반 정규화",
};
export const taskName = (key: string) => tasks[key] ?? key;
export const workerName = (name: string) => workers[name] ?? name;
export const stageName = (stage: string) =>
  stage === "norm" ? "정규화" : stage.toUpperCase();
