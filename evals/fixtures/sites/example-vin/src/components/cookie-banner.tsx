"use client";

import { grantAnalytics, revokeAnalytics } from "@/lib/consent/google-consent";
import { setAnalyticsConsent } from "@/lib/consent/use-analytics-consent";

export default function CookieBanner() {
  return (
    <div role="dialog" aria-label="Cookies">
      <p>Vi använder cookies för statistik.</p>
      <button type="button" onClick={() => { grantAnalytics(); setAnalyticsConsent(true); }}>Godkänn</button>
      <button type="button" onClick={() => { revokeAnalytics(); setAnalyticsConsent(false); }}>Neka</button>
    </div>
  );
}
