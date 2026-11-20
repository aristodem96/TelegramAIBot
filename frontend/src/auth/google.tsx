import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { api, unwrap } from "@/api/client";
import i18n from "@/i18n";

export function useGoogleConfig() {
  return useQuery({
    queryKey: ["auth", "google-config"],
    staleTime: 10 * 60_000,
    retry: false,
    queryFn: async () => unwrap(await api.GET("/api/v1/auth/google/config")),
  });
}

const GIS_SRC = "https://accounts.google.com/gsi/client";

type GoogleIdApi = {
  initialize: (options: {
    client_id: string;
    callback: (response: { credential?: string }) => void;
    ux_mode?: "popup" | "redirect";
    auto_select?: boolean;
    cancel_on_tap_outside?: boolean;
  }) => void;
  renderButton: (parent: HTMLElement, options: Record<string, string | number>) => void;
};

const idApi = () =>
  (window as unknown as { google?: { accounts?: { id?: GoogleIdApi } } }).google
    ?.accounts?.id;

let gisScript: Promise<void> | null = null;

function loadGis(): Promise<void> {
  if (idApi()) return Promise.resolve();
  gisScript ??= new Promise<void>((resolve, reject) => {
    const script = document.createElement("script");
    script.src = GIS_SRC;
    script.async = true;
    script.onload = () => resolve();
    script.onerror = () => {
      gisScript = null;
      script.remove();
      reject(new Error("Google Identity Services did not load"));
    };
    document.head.appendChild(script);
  });
  return gisScript;
}

// Google allows one `initialize` per page: the callback hands the token to whichever button is on the screen now.
let initializedFor: string | null = null;
let onCredential: ((credential: string) => void) | null = null;

/** "Continue with Google" (ADR-059): Google's own button (in its iframe) gives a signed ID token; the server checks it,
 * nothing here is trusted. */
export function GoogleLoginButton({
  clientId,
  onCredential: handler,
}: {
  clientId: string;
  onCredential: (credential: string) => void;
}) {
  const { t } = useTranslation();
  const box = useRef<HTMLDivElement>(null);
  const [failed, setFailed] = useState(false);
  const latest = useRef(handler);
  latest.current = handler;

  useEffect(() => {
    let alive = true;
    const own = (credential: string) => latest.current(credential);
    onCredential = own;
    loadGis().then(
      () => {
        const id = idApi();
        if (!alive || !id || !box.current) return;
        if (initializedFor !== clientId) {
          id.initialize({
            client_id: clientId,
            ux_mode: "popup",
            callback: (response) => response.credential && onCredential?.(response.credential),
          });
          initializedFor = clientId;
        }
        id.renderButton(box.current, {
          type: "standard",
          theme: "outline",
          size: "large",
          text: "continue_with",
          shape: "rectangular",
          logo_alignment: "center",
          width: Math.min(400, Math.max(200, box.current.clientWidth || 320)),
          locale: i18n.language.slice(0, 2),
        });
      },
      () => alive && setFailed(true),
    );
    return () => {
      alive = false;
      if (onCredential === own) onCredential = null;
    };
  }, [clientId]);

  return (
    <div className="flex flex-col items-center gap-1" data-testid="google-login">
      {/* Google's iframe is light: under the site's dark `color-scheme` the browser paints the whole iframe white
          (wider than the button). The same scheme as the iframe keeps it transparent. */}
      <div ref={box} className="flex min-h-10 w-full justify-center [color-scheme:light]" />
      {failed && (
        <p role="alert" className="text-xs text-destructive">
          {t("auth.googleUnavailable")}
        </p>
      )}
    </div>
  );
}
