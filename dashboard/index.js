// Ariadne adds no web-dashboard tab: its UI is the desktop/webapp plugin
// (desktop/plugin.js), which reads plugin_api.py. Registering an empty component
// keeps the dashboard from reporting this bundle as broken.
window.__HERMES_PLUGINS__?.register("ariadne-memory", function AriadneNoTab() {
  return null;
});
