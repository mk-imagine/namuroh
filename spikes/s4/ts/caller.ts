// S4's TypeScript caller: exchanges the contract's types with the Go service.
// gen/contract.ts is generated from contract/contract.json at build time.
// Node runs this file directly (type stripping); tsc only checks it.
import type { Heartbeat, HeartbeatAck, Manifest } from "./gen/contract.ts";

// Node's process, declared here so the check needs no @types/node.
declare const process: { env: Record<string, string | undefined> };
const base = process.env.SVC_URL ?? "http://svc-go:8000";
let failed = 0;

function report(ok: boolean, what: string): void {
  if (!ok) failed++;
  console.log(`${ok ? "PASS" : "FAIL"} ts: ${what}`);
}

// json() returns any, so these are casts, not checks: TypeScript types don't exist at runtime.
const manifestResponse = await fetch(`${base}/manifest`);
const manifest = (await manifestResponse.json()) as Manifest;
report(
  manifestResponse.ok && manifest.version >= 1,
  `GET /manifest typed as Manifest: id ${manifest.id}, version ${manifest.version}, ${manifest.permissions.length} permission(s)`,
);

const heartbeat: Heartbeat = {
  service_id: "caller-ts",
  instance_id: "0b9d7c6e-5f4a-4b3c-8d2e-1f0a9b8c7d6e",
  base_url: "http://caller-ts:8000",
  health_path: "/healthz",
  data_paths: ["/posts"],
  status: "ready",
  load: 0.5,
  sent_at: new Date().toISOString(),
};
const ackResponse = await fetch(`${base}/heartbeat`, {
  method: "POST",
  headers: { "content-type": "application/json" },
  body: JSON.stringify(heartbeat),
});
const ack = (await ackResponse.json()) as HeartbeatAck;
report(
  ackResponse.ok && ack.accepted && ack.service_id === heartbeat.service_id && ack.ttl_seconds >= 1,
  `POST /heartbeat answered with a HeartbeatAck: accepted ${ack.accepted}, ttl ${ack.ttl_seconds} s`,
);
if (failed) throw new globalThis.Error(`${failed} check(s) failed`);
