import type { components } from "./generated/api.js";

type Schemas = components["schemas"];

export type CopilotResult = Pick<
  Schemas["CopilotAnswer"],
  "answer" | "unknowns" | "workspace_notes"
> &
  Partial<
    Pick<
      Schemas["CopilotAnswer"],
      "references" | "usage" | "fallback_reason" | "tool_trace" | "mode"
    >
  > & {
    sections?: Pick<
      Schemas["AnswerSection"],
      "finding_id" | "rule_id" | "title" | "summary"
    >[];
    evidence?: Pick<Schemas["EvidenceChip"], "id" | "kind">[];
    suggested_fixes?: Pick<Schemas["SuggestedFix"], "id" | "title">[];
  };

export type EditorCopilotMessage =
  | { type: "availability"; available: boolean }
  | { type: "answer"; id: string; result: CopilotResult }
  | { type: "error"; id: string };
