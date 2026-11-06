// Configuration for the mrChatAgent frontend.
//
// APP_CONFIG is read by app.js. apiBaseUrl is the prefix the frontend prepends
// to API requests (currently only POST /api/chat). Empty string means
// same-origin: the browser sends the request to whatever host served this
// page. That is the right default when the API Gateway fronts both the
// static assets and /api.
//
// To point the frontend at a separately hosted backend during development,
// create frontend/config.local.js (gitignored) with:
//
//   window.APP_CONFIG = { apiBaseUrl: "http://localhost:8000" };
//
// config.local.js, if present, is loaded by index.html after this file and
// its values take precedence.

window.APP_CONFIG = window.APP_CONFIG || {
  apiBaseUrl: "http://127.0.0.1:8000",
};
