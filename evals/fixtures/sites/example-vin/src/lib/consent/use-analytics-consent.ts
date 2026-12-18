"use client";

import { useSyncExternalStore } from "react";
import { grantAnalytics } from "./google-consent";

// The visitor's choice is stored in localStorage and reported again on every
// page load, so returning visitors get the consent signals before GTM renders.
const STORAGE_KEY = "analytics-consent";
const listeners = new Set<() => void>();
let hasConsent = false;

if (typeof window !== "undefined" && localStorage.getItem(STORAGE_KEY) === "granted") {
  grantAnalytics();
  hasConsent = true;
}

export function setAnalyticsConsent(isGiven: boolean) {
  localStorage.setItem(STORAGE_KEY, isGiven ? "granted" : "denied");
  hasConsent = isGiven;
  for (const listener of listeners) listener();
}

export function useAnalyticsConsent() {
  return useSyncExternalStore(
    (listener) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    () => hasConsent,
    () => false,
  );
}
