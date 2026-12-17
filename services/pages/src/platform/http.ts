// The contract at runtime (ADR 0008, rule 3) and the error shape. The
// generated types are erased at runtime, so what the service receives is
// checked against the contract's own JSON Schema with Ajv, loaded at start:
// the check and the types come from one file, so they can't drift. Request
// bodies arrive with editing; for now, the slug in the path.
import type { ServerResponse } from "node:http";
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

export function writeJSON(res: ServerResponse, status: number, body: unknown, headers: Record<string, string> = {}): void {
  const data = JSON.stringify(body) + "\n";
  res.writeHead(status, { "Content-Type": "application/json", "Content-Length": Buffer.byteLength(data), ...headers });
  res.end(data);
}

export function writeError(res: ServerResponse, status: number, message: string, headers: Record<string, string> = {}): void {
  const body: ErrorBody = { error: message };
  writeJSON(res, status, body, headers);
}
