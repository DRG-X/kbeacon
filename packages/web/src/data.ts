import { createApiClient } from "./api";
import type { components } from "./generated/api";

type Schemas = components["schemas"];
export type Snapshot = Awaited<ReturnType<typeof readGraph>>;
export type RosNode = Schemas["Node"];
export type Topic = Schemas["Topic"];
export type Endpoint = Schemas["Endpoint"];
export type Frame = NonNullable<NonNullable<Snapshot["tf"]>["frames"]>[number];
export type Finding = Schemas["Finding"];
export type LogEntry = Schemas["LogEntry"];
export type HealthReport = Schemas["HealthReport"];

export const FINDING_STATUS_LABELS: Record<Finding["status"], string> = {
  open: "Open",
  ack: "Acknowledged",
  muted: "Muted",
  resolved: "Resolved",
};

export const api = createApiClient();
export const STALE_MS = 5_000;
const NUMBER_FORMAT = new Intl.NumberFormat("en", { maximumFractionDigits: 2 });

export class ApiError extends Error {
  constructor(public readonly status: number) {
    super(
      status === 503
        ? "The ROS source is unavailable."
        : `The request failed (${status}).`,
    );
  }
}

export async function readApi<T>(
  request: Promise<{ data?: T | undefined; response: Response }>,
): Promise<T> {
  const { data, response } = await request;
  if (!response.ok || data === undefined) {
    throw new ApiError(response.status);
  }
  return data;
}

export function sourceParams(source: string) {
  return { query: { source: source || null } };
}

export function readGraph(source: string) {
  return readApi(api.GET("/api/v1/graph", { params: sourceParams(source) }));
}

export function readFindings(source: string) {
  return readApi(
    api.GET("/api/v1/findings", {
      params: {
        query: { ...sourceParams(source).query, include_resolved: true },
      },
    }),
  );
}

export function readLogs(source: string) {
  return readApi(api.GET("/api/v1/logs", { params: sourceParams(source) }));
}

export function runDoctor(source: string) {
  return readApi(
    api.POST("/api/v1/doctor/run", { params: sourceParams(source) }),
  );
}

export function logKey(log: LogEntry) {
  return JSON.stringify([log.node, log.level, log.message]);
}

export function topicEndpoints(nodes: readonly RosNode[]) {
  const topics = new Map<string, Endpoint[]>();
  for (const node of nodes) {
    for (const endpoint of node.endpoints ?? []) {
      const existing = topics.get(endpoint.topic);
      if (existing) existing.push(endpoint);
      else topics.set(endpoint.topic, [endpoint]);
    }
  }
  return topics;
}

export function displayNumber(value: number | null | undefined, unit = "") {
  if (value === undefined || value === null) return "—";
  return `${NUMBER_FORMAT.format(value)}${unit}`;
}

export function displayTime(timestamp: string) {
  return new Intl.DateTimeFormat("en", {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hourCycle: "h23",
  }).format(new Date(timestamp));
}

export function displayAge(ms: number | null | undefined) {
  if (ms === undefined || ms === null) return "—";
  if (ms >= 3_600_000) return displayNumber(ms / 3_600_000, " h");
  if (ms >= 60_000) return displayNumber(ms / 60_000, " min");
  return ms < 1_000
    ? displayNumber(ms, " ms")
    : displayNumber(ms / 1_000, " s");
}

export function displayBandwidth(value: number | null | undefined) {
  if (value === undefined || value === null) return "—";
  if (value >= 1_000_000) return displayNumber(value / 1_000_000, " MB/s");
  if (value >= 1_000) return displayNumber(value / 1_000, " kB/s");
  return displayNumber(value, " B/s");
}

export function formatTypeName(type: string) {
  return type.replaceAll("_", " ");
}

export function matchesSearch(value: string, search: string) {
  return value.toLowerCase().includes(search.trim().toLowerCase());
}
