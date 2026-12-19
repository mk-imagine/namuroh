// The CSP check as run: playwright-cli run-code --filename=csp-route.js, with
// the spike copied to ROOT inside the browser's output folder. Serves
// http://namuroh.test/ from those files with Content-Security-Policy:
// default-src 'self' on every answer. (tools/serve.py is the Docker server
// alternative; the browser's proxy couldn't reach it here.)
async page => {
  const root = 'ROOT';
  const types = { html: 'text/html; charset=utf-8', css: 'text/css; charset=utf-8' };
  await page.context().route('http://namuroh.test/**', async route => {
    const u = new URL(route.request().url());
    const ext = u.pathname.split('.').pop();
    if (!types[ext]) return route.fulfill({ status: 404, body: 'not found', headers: { 'content-security-policy': "default-src 'self'" } });
    await route.fulfill({ path: root + u.pathname, headers: { 'content-type': types[ext], 'content-security-policy': "default-src 'self'", 'cache-control': 'no-store' } });
  });
  return 'routed';
}
