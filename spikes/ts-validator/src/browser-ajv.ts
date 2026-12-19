// The browser's cost of Ajv compiling at runtime: what the app would load
// to check the pages service's answers against the contract in the browser.
import { Ajv2020 } from "ajv/dist/2020.js";
import addFormats from "ajv-formats";
import contract from "../schemas/pages.json" with { type: "json" };
const ajv = new Ajv2020({ strict: true });
addFormats.default(ajv, ["date-time"]);
ajv.addSchema(contract, "pages.json");
export const isPage = ajv.getSchema("pages.json#/$defs/Page")!;
export const isPageList = ajv.getSchema("pages.json#/$defs/PageList")!;
export const isPageRecord = ajv.getSchema("pages.json#/$defs/PageRecord")!;
