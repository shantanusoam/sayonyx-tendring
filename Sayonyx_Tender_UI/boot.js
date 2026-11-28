'use strict';
// Container auto-connect. Loads after app.js, which has already rendered the demo workspace and
// exposed loadLive / draw / go / tell as globals.
//
// config.js is written at container start. The token sent from here is a placeholder: the reverse
// proxy replaces the Authorization header server-side, so the real partner grant never reaches the
// browser. Running the UI from a plain file:// or static host leaves config.js absent and the demo
// workspace untouched, which is the intended fallback.
(function () {
  var cfg = window.SAYONYX_CONFIG;
  if (!cfg || cfg.autoconnect === false) return;

  var connection = {
    base: (cfg.base || window.location.origin).replace(/\/$/, ''),
    token: cfg.token || 'proxy-injected',
    tenant: cfg.tenant || 'grasp-electricals'
  };

  function onFailure(error) {
    // Leave the demo workspace in place. A console that silently shows fixtures as if they were
    // live records would misrepresent the feed, so say plainly which one is on screen.
    var reason = (error && error.message) || 'Engine unreachable';
    if (typeof window.tell === 'function') {
      window.tell('Live engine unavailable (' + reason + '). Showing the demo workspace.');
    }
    if (window.console) window.console.warn('[sayonyx] auto-connect failed:', error);
  }

  window.addEventListener('load', function () {
    Promise.resolve()
      .then(function () { return window.loadLive(connection); })
      .then(function () {
        if (typeof window.go === 'function') window.go('Triage queue');
        if (typeof window.draw === 'function') window.draw();
        if (typeof window.tell === 'function') {
          window.tell('Connected to the engine as tenant ' + connection.tenant + '.');
        }
      })
      .catch(onFailure);
  });
})();
