// Request bodies at the trust boundary (#48). The generated types are erased
// at runtime, so each body is checked against the contract's own JSON Schema
// with Ajv before it is typed. The schema is the one the types come from, so
// the two can't drift.
import type { IncomingMessage, ServerResponse } from "node:http";
import { readFileSync } from "node:fs";
import { Ajv2020, type ValidateFunction } from "ajv/dist/2020.js";
import addFormats from "ajv-formats";
import type { Error as ErrorBody } from "../gen/contract.ts";

export const MAX_BODY = 1 << 20;

// strict: an unknown keyword in the contract fails at start, not silently.
// No coercion, no defaults, no removing fields: the body is checked as sent.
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

export type Decoded<T> = { ok: true; value: T } | { ok: false; error: string };

// Reads one JSON value of at most MAX_BODY bytes, and checks it against the
// shape. Every error is safe to send back with 400. JSON.parse already refuses
// an empty body, two values and anything that isn't JSON; null is refused by
// name, since it is what generated decoders let through (ADR 0008, rule 2).
export async function decode<T>(req: IncomingMessage, validate: ValidateFunction<T>): Promise<Decoded<T>> {
  const chunks: Buffer[] = [];
  let size = 0;
  for await (const chunk of req as AsyncIterable<Buffer>) {
    size += chunk.length;
    if (size > MAX_BODY) return { ok: false, error: `the body is over ${MAX_BODY} bytes` };
    chunks.push(chunk);
  }
  let value: unknown;
  try {
    value = JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(Buffer.concat(chunks)));
  } catch {
    return { ok: false, error: "the body is not JSON" };
  }
  if (value === null) return { ok: false, error: "the body is null" };
  if (!validate(value)) {
    const e = validate.errors?.[0];
    return { ok: false, error: e ? `${e.instancePath || "the body"} ${e.message}` : "the body breaks the contract" };
  }
  return { ok: true, value };
}

export function writeJSON(res: ServerResponse, status: number, body: unknown): void {
  const data = JSON.stringify(body) + "\n";
  res.writeHead(status, { "Content-Type": "application/json", "Content-Length": Buffer.byteLength(data) });
  res.end(data);
}

export function writeError(res: ServerResponse, status: number, message: string): void {
  const body: ErrorBody = { error: message };
  writeJSON(res, status, body);
}
