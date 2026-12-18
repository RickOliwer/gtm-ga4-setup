declare global {
  interface Window {
    dataLayer?: unknown[];
  }
}

let hasSentDefaults = false;

function gtag(..._command: unknown[]) {
  window.dataLayer = window.dataLayer ?? [];
  // GTM only accepts consent commands pushed as an `arguments` object.
  window.dataLayer.push(arguments);
}

function sendDefaults() {
  if (hasSentDefaults) return;
  hasSentDefaults = true;
  gtag("consent", "default", {
    ad_storage: "denied",
    ad_user_data: "denied",
    ad_personalization: "denied",
    analytics_storage: "denied",
  });
}

// Called by the cookie banner before Google Tag Manager is rendered.
export function grantAnalytics() {
  sendDefaults();
  gtag("consent", "update", { analytics_storage: "granted" });
}

export function revokeAnalytics() {
  if (!hasSentDefaults) return;
  gtag("consent", "update", { analytics_storage: "denied" });
}
