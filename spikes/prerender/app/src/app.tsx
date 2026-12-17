import { LocationProvider, Route, Router } from "preact-iso";
import { Admin } from "./pages/admin";
import { Home } from "./pages/home";
import { NotFound } from "./pages/not-found";
import { InitialPage, Page } from "./pages/page";
import { Quakes } from "./pages/quakes";
import type { Initial } from "./page-data";
import { GATEWAY_PATHS } from "./routes";

// Links the app routes itself; the gateway's paths are full page loads.
const IN_APP = new RegExp(`^/(?!(?:${GATEWAY_PATHS.join("|")})(?:/|$))`);

export function App({ initial }: { initial: Initial }) {
  return (
    <InitialPage.Provider value={initial}>
      <LocationProvider scope={IN_APP}>
        <nav>
          <a href="/">Home</a> · <a id="to-cv" href="/cv">CV</a> · <a id="to-about" href="/about">About</a> ·{" "}
          <a href="/quakes">Quakes</a>
        </nav>
        <main>
          <Router>
            <Route path="/" component={Home} />
            <Route path="/quakes" component={Quakes} />
            <Route path="/admin/*" component={Admin} />
            <Route path="/:slug" component={Page} />
            <Route default component={NotFound} />
          </Router>
        </main>
        <footer id="release">release {__RELEASE__}</footer>
      </LocationProvider>
    </InitialPage.Provider>
  );
}
