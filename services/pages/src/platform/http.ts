// The contract at runtime (ADR 0008, rule 3) and the error shape. The
// generated types are erased at runtime, so what the service receives is
// checked against the contract's own JSON Schema with Ajv, loaded at start:
// the check and the types come from one file, so they can't drift: the slug
// in the path, and request bodies (spikes/ts-service's pattern, #48).
import type { IncomingMessage, ServerResponse } from "node:http";
import { readFileSync } from "node:fs";
import { Ajv2020, type ValidateFunction } from "ajv/dist/2020.js";
import addFormats from "ajv-formats";
import type { Error as ErrorBody } from "../../contract/contract.ts";

// strict: an unknown keyword in the contract fails at start, not silently.
// No coercion, no defaults, no removing fields: a value is checked as sent.
const ajv = new Ajv2020({ strict: true, allErrors: false, coerceTypes: false, useDefaults: false });
// ajv-formats is CommonJS: under nodenext its plugin is the import's .default.
addFormats.default(ajv, ["uuid", "date-time", "date", "uri", "email"]);

export function loadContract(path: string): void {
  ajv.addSchema(JSON.parse(readFileSync(path, "utf8")), "contract.json");
}

// The validator for one shape, by its $defs name, as a type guard.
export function shape<T>(name: string): ValidateFunction<T> {
  const v = ajv.getSchema<T>(`contract.json#/$defs/${name}`);
  if (!v) throw new Error(`contract.json has no $defs/${name}`);
  return v;
}

export type Decoded<T> = { ok: true; value: T } | { ok: false; status: 400 | 413; error: string };

// Reads one JSON value of at most `max` bytes, and checks it against the
// shape. Every error is safe to send back. A body over the limit is read to
// its end and dropped, unkept, so the 413 reaches a client still sending
// rather than a reset connection. JSON.parse already refuses an empty body,
// two values and anything that isn't JSON, and the UTF-8 decoder bytes that
// aren't UTF-8; null is refused by name, since it is what generated decoders
// let through (ADR 0008, rule 2), and so is a lone surrogate (below).
export async function readJSON<T>(req: IncomingMessage, validate: ValidateFunction<T>, max: number): Promise<Decoded<T>> {
  const tooLarge = { ok: false, status: 413, error: `the body is over ${max} bytes` } as const;
  const declared = Number(req.headers["content-length"] ?? 0);
  const chunks: Buffer[] = [];
  let size = 0;
  for await (const chunk of req as AsyncIterable<Buffer>) {
    size += chunk.length;
    if (size > max || declared > max) {
      chunks.length = 0;
      continue;
    }
    chunks.push(chunk);
  }
  if (size > max || declared > max) return tooLarge;
  let value: unknown;
  try {
    value = JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(Buffer.concat(chunks)));
  } catch {
    return { ok: false, status: 400, error: "the body is not JSON" };
  }
  if (value === null) return { ok: false, status: 400, error: "the body is null" };
  if (!wellFormed(value)) return { ok: false, status: 400, error: "the body holds text that isn't Unicode: a lone surrogate" };
  if (!validate(value)) {
    const e = validate.errors?.[0];
    return { ok: false, status: 400, error: e ? `${e.instancePath || "the body"} ${e.message}` : "the body breaks the contract" };
  }
  return { ok: true, value };
}

// Whether every string in a parsed value, keys included, is well-formed
// UTF-16. JSON allows an unpaired \ud800 escape and JSON.parse keeps it, but
// node-oracledb writes U+FFFD in its place, so the value stored wouldn't be
// the value checked (#48). Rust's serde_json refuses it while parsing.
function wellFormed(v: unknown): boolean {
  if (typeof v === "string") return v.isWellFormed();
  if (Array.isArray(v)) return v.every(wellFormed);
  if (v !== null && typeof v === "object") return Object.entries(v).every(([k, x]) => k.isWellFormed() && wellFormed(x));
  return true;
}

export function writeJSON(res: ServerResponse, status: number, body: unknown, headers: Record<string, string> = {}): void {
  const data = JSON.stringify(body) + "\n";
  res.writeHead(status, { "Content-Type": "application/json", "Content-Length": Buffer.byteLength(data), ...headers });
  res.end(data);
}

export function writeError(res: ServerResponse, status: number, message: string, headers: Record<string, string> = {}): void {
  const body: ErrorBody = { error: message };
  writeJSON(res, status, body, headers);
}
