// Whether Ajv's runtime compile needs eval-like code generation, which a CSP
// without 'unsafe-eval' (the app's default-src 'self') blocks. Node's
// --disallow-code-generation-from-strings is the same switch V8 flips for
// such a CSP.
import { Ajv2020 } from "ajv/dist/2020.js";
const ajv = new Ajv2020({ strict: true });
try {
  ajv.compile({ type: "object", properties: { a: { type: "number", minimum: 1 } } });
  console.log("runtime compile: OK (code generation allowed)");
} catch (e) {
  console.log("runtime compile: FAILED:", (e as Error).message);
}
