// Top-level paths a page's slug can't take (ADR 0019): the app's own routes,
// the gateway's paths (Caddy sends them to the gateway, ADR 0018), and the
// app's server's own. check-reserved.ts fails the build unless the pages
// contract's reserved slugs cover all three, and its pattern is SLUG's.
export const APP_ROUTES = ["admin", "me", "quakes", "lottery"] as const;
export const GATEWAY_PATHS = ["api", "login", "logout", "callback", "backchannel-logout", "healthz"] as const;
export const SERVER_PATHS = ["assets"] as const;

// contracts/pages' Slug pattern: an address that isn't one is not found,
// with no call to the pages service.
export const SLUG = "^[a-z0-9]+(?:-[a-z0-9]+)*$";
