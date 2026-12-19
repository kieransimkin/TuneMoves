export interface NoteItem {
  start: number;
  end: number;
  value: number;
  label?: string;
}

export interface ProjectSnapshot {
  schema_version: 1;
  project_id: string;
  revision: number;
  title: string;
  duration_seconds: number;
  lanes: { id: string; title: string; kind: "midi"; content: { type: "notes"; items: NoteItem[] } }[];
  grid: { time: number; label?: string; emphasis?: boolean }[];
}

function record(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error("Expected a JSON object.");
  return value as Record<string, unknown>;
}

function text(value: unknown, name: string): string {
  if (typeof value !== "string" || value.length > 512) throw new Error(`${name} must be text of at most 512 characters.`);
  return value;
}

function number(value: unknown, name: string): number {
  if (typeof value !== "number" || !Number.isFinite(value) || value < 0) throw new Error(`${name} must be a finite nonnegative number.`);
  return value;
}

function array(value: unknown, limit: number, name: string): unknown[] {
  if (!Array.isArray(value) || value.length > limit) throw new Error(`${name} exceeds the preview limit or is not an array.`);
  return value;
}

/** Accept only the versioned display DTO. No paths, URLs, HTML or commands enter it. */
export function validateSnapshot(value: unknown): ProjectSnapshot {
  const data = record(value);
  if (data.schema_version !== 1) throw new Error("Unsupported timeline snapshot version.");
  const revision = number(data.revision, "revision");
  if (!Number.isSafeInteger(revision)) throw new Error("revision must be a safe integer.");
  const duration = number(data.duration_seconds, "duration_seconds");
  if (duration > 604800) throw new Error("The preview supports projects up to seven days long.");
  const seen = new Set<string>();
  let notes = 0;
  const lanes = array(data.lanes, 256, "lanes").map((entry) => {
    const lane = record(entry);
    const id = text(lane.id, "lane id");
    if (!id || seen.has(id)) throw new Error("Lane IDs must be unique and nonempty.");
    seen.add(id);
    const content = record(lane.content);
    if (lane.kind !== "midi" || content.type !== "notes") throw new Error("This preview accepts MIDI note lanes only.");
    const items = array(content.items, 100000, "notes").map((entry) => {
      const item = record(entry);
      const start = number(item.start, "note start");
      const end = number(item.end, "note end");
      const pitch = number(item.value, "note value");
      if (end < start || end > 604800 || !Number.isInteger(pitch) || pitch > 127) throw new Error("Invalid note range or MIDI pitch.");
      return { start, end, value: pitch, ...(item.label === undefined ? {} : { label: text(item.label, "note label") }) };
    });
    notes += items.length;
    if (notes > 100000) throw new Error("The preview supports at most 100,000 notes.");
    return { id, title: text(lane.title, "lane title"), kind: "midi" as const, content: { type: "notes" as const, items } };
  });
  const grid = array(data.grid, 20000, "grid").map((entry) => {
    const marker = record(entry);
    const time = number(marker.time, "grid time");
    if (time > 604800) throw new Error("Grid time exceeds the preview limit.");
    if (marker.emphasis !== undefined && typeof marker.emphasis !== "boolean") throw new Error("Invalid grid emphasis.");
    return { time, ...(marker.label === undefined ? {} : { label: text(marker.label, "grid label") }), ...(marker.emphasis === undefined ? {} : { emphasis: marker.emphasis }) };
  });
  return { schema_version: 1, project_id: text(data.project_id, "project_id"), revision, title: text(data.title, "title"), duration_seconds: duration, lanes, grid };
}

export const demo: ProjectSnapshot = {
  schema_version: 1, project_id: "browser-original-demo", revision: 0,
  title: "First phrases", duration_seconds: 8,
  lanes: [
    { id: "melody", title: "Melody", kind: "midi", content: { type: "notes", items: [60, 63, 67, 70, 67, 63, 62, 67].map((value, index) => ({ start: index, end: index + 0.8, value, label: "Original demo" })) } },
    { id: "bass", title: "Bass", kind: "midi", content: { type: "notes", items: [36, 39, 34, 31].map((value, index) => ({ start: index * 2, end: index * 2 + 1.75, value })) } },
  ],
  grid: Array.from({ length: 17 }, (_, index) => ({ time: index / 2, label: index % 4 === 0 ? String(index / 4 + 1) : "", emphasis: index % 4 === 0 })),
};
