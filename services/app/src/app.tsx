import { LocationProvider, Route, Router } from "preact-iso";
import { Nav } from "./nav";
import { SignedOutNotice } from "./notice";
import { Admin } from "./pages/admin";
import { Home } from "./pages/home";
import { Me } from "./pages/me";
import { NotFound } from "./pages/not-found";
import { SessionProvider } from "./session";

// Links the app routes itself. The gateway's paths, which Caddy sends to the
// gateway (ADR 0018), are full page loads: preact-iso would otherwise route
// /login in the browser. No route of the app may use them.
const IN_APP = /^\/(?!(api|login|logout|callback|backchannel-logout|healthz)(\/|\?|$))/;

export function App() {
  return (
    <LocationProvider scope={IN_APP}>
      <SessionProvider>
        <Nav />
        <main>
          <SignedOutNotice />
          <Router>
            <Route path="/" component={Home} />
            <Route path="/me" component={Me} />
            <Route path="/admin" component={Admin} />
            <Route path="/admin/*" component={Admin} />
            <Route default component={NotFound} />
          </Router>
        </main>
      </SessionProvider>
    </LocationProvider>
  );
}
