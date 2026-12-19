    <header class="site-header">
      <div class="frame">
        <a class="brand" href="/"><span class="seal" aria-hidden="true"><span>나</span><span>무</span></span>namuroh</a>
        <nav class="site-nav" aria-label="Site">
          <ul>
            <li><a href="/"{{CUR_HOME}}>Home</a></li>
            <li><a id="nav-me" href="/me">Me</a></li>
            <li><a id="nav-admin" href="/admin"{{CUR_ADMIN}}>Admin</a></li>
            <li>
              <form id="sign-out-form" method="post" action="/logout">
                <button id="sign-out" type="submit">Sign out</button>
              </form>
            </li>
          </ul>
        </nav>
      </div>
    </header>
