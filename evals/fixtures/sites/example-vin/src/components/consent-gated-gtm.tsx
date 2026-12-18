"use client";

import { GoogleTagManager } from "@next/third-parties/google";
import { useAnalyticsConsent } from "@/lib/consent/use-analytics-consent";

// GTM is only added to the page after the visitor accepted analytics cookies.
export default function ConsentGatedGtm() {
  const hasConsent = useAnalyticsConsent();
  if (!hasConsent) return null;
  return <GoogleTagManager gtmId="GTM-TEST123" />;
}
