import { LocationProvider, Route, Router } from "preact-iso";
import { Nav } from "./nav";
import { SignedOutNotice } from "./notice";
import { Admin } from "./pages/admin";
import { Home } from "./pages/home";
import { Lottery } from "./pages/lottery";
import { Me } from "./pages/me";
import { NotFound } from "./pages/not-found";
import { Page } from "./pages/page";
import { Quakes } from "./pages/quakes";
import { type InitialHolder, InitialPage } from "./page-data";
import { GATEWAY_PATHS } from "./routes";
import { SessionProvider } from "./session";

// Links the app routes itself. The gateway's paths, which Caddy sends to the
// gateway (ADR 0018), are full page loads: preact-iso would otherwise route
// /login in the browser. No route of the app may use them.
const IN_APP = new RegExp(`^/(?!(${GATEWAY_PATHS.join("|")})(/|\\?|$))`);

// initial: what the document holds (page-data.ts), for the first render.
export function App({ initial = { value: null, used: true } }: { initial?: InitialHolder }) {
  return (
    <InitialPage.Provider value={initial}>
      <LocationProvider scope={IN_APP}>
        <SessionProvider>
          <Nav />
          <main>
            <SignedOutNotice />
            <Router>
              <Route path="/" component={Home} />
              <Route path="/me" component={Me} />
              <Route path="/quakes" component={Quakes} />
              <Route path="/lottery" component={Lottery} />
              <Route path="/admin" component={Admin} />
              <Route path="/admin/*" component={Admin} />
              <Route path="/:slug" component={Page} />
              <Route default component={NotFound} />
            </Router>
          </main>
        </SessionProvider>
      </LocationProvider>
    </InitialPage.Provider>
  );
}
