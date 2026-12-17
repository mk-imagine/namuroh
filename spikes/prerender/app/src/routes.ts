// Top-level paths a page's slug can't take (ADR 0018): the app's own routes,
// the gateway's paths, and the app's server's own. check-reserved.ts fails the
// build unless the pages contract's reserved list covers all three.
export const APP_ROUTES = ["admin", "quakes"] as const;
export const GATEWAY_PATHS = ["api", "login", "callback", "logout", "backchannel-logout", "healthz"] as const;
export const SERVER_PATHS = ["assets"] as const;
