// Navigations the service worker must leave to the server: the engine's own paths, and on the
export const navigateFallbackDenylist: RegExp[] = [
  /^\/v1\//,
  /^\/health/,
  /^\/dashboard/,
  /^\/api\//,
  /^\/oauth2\//,
  /^\/agent\//,
  /^\/reviews/,
  /^\/queue/,
];
