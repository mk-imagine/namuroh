import { LocationProvider, Route, Router } from "preact-iso";
import { Admin } from "./pages/admin";
import { Hello } from "./pages/hello";
import { Home } from "./pages/home";
import { Me } from "./pages/me";
import { NotFound } from "./pages/not-found";

// Links the app routes itself. The gateway's own paths are full page loads:
// preact-iso would otherwise route /login in the browser.
const IN_APP = /^\/(?!api\/|login|logout|callback|healthz)/;

export function App() {
  return (
    <LocationProvider scope={IN_APP}>
      <nav>
        <a href="/">Home</a> · <a href="/hello">Hello</a> · <a href="/me">Me</a>
      </nav>
      <main>
        <Router>
          <Route path="/" component={Home} />
          <Route path="/hello" component={Hello} />
          <Route path="/me" component={Me} />
          <Route path="/admin/*" component={Admin} />
          <Route default component={NotFound} />
        </Router>
      </main>
    </LocationProvider>
  );
}
