import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { api, unwrap } from "@/api/client";
import type { components } from "@/api/schema";
import { Button } from "@/components/ui/button";
import i18n from "@/i18n";

/** What the Telegram Login Widget returns (`id`, `first_name`, `username`, `photo_url`, `auth_date`, `hash` ...). */
export type TelegramAuth =
  components["schemas"]["TelegramLoginRequest"]["auth"];

export function useTelegramConfig() {
  return useQuery({
    queryKey: ["auth", "telegram-config"],
    staleTime: 10 * 60_000,
    retry: false,
    queryFn: async () => unwrap(await api.GET("/api/v1/auth/telegram/config")),
  });
}

const WIDGET_SRC = "https://telegram.org/js/telegram-widget.js?22";

type TelegramLoginApi = {
  auth: (
    options: { bot_id: number; request_access?: string; lang?: string },
    callback: (user: TelegramAuth | false) => void,
  ) => void;
};

const loginApi = () =>
  (window as unknown as { Telegram?: { Login?: TelegramLoginApi } }).Telegram
    ?.Login;

let widgetScript: Promise<void> | null = null;

/** Loads telegram.org's script once. Only its `Telegram.Login.auth` is used: the ready-made button of that script
 * (`data-onauth`) runs the attribute through `eval`, which the Content-Security-Policy rightly forbids. */
function loadWidgetScript(): Promise<void> {
  if (loginApi()) return Promise.resolve();
  widgetScript ??= new Promise<void>((resolve, reject) => {
    const script = document.createElement("script");
    script.src = WIDGET_SRC;
    script.async = true;
    script.onload = () => resolve();
    script.onerror = () => {
      widgetScript = null;
      script.remove();
      reject(new Error("telegram-widget.js did not load"));
    };
    document.head.appendChild(script);
  });
  return widgetScript;
}

/** "Continue with Telegram": opens Telegram's own pop-up and calls us back with the signed data. The server checks the
 * signature: nothing the pop-up says is trusted here. The click must open the pop-up at once (browsers block pop-ups
 * that come later), so the script is loaded beforehand and the button waits for it. */
export function TelegramLoginButton({
  botId,
  onAuth,
}: {
  botId: number;
  onAuth: (data: TelegramAuth) => void;
}) {
  const { t } = useTranslation();
  const [ready, setReady] = useState(() => Boolean(loginApi()));
  const [failed, setFailed] = useState(false);
  const latest = useRef(onAuth);
  latest.current = onAuth;

  useEffect(() => {
    let alive = true;
    loadWidgetScript().then(
      () => alive && setReady(true),
      () => alive && setFailed(true),
    );
    return () => {
      alive = false;
    };
  }, []);

  return (
    <div
      className="flex flex-col items-center gap-1"
      data-testid="telegram-login"
    >
      <Button
        type="button"
        variant="outline"
        className="w-full"
        disabled={!ready}
        onClick={() =>
          loginApi()?.auth(
            {
              bot_id: botId,
              request_access: "write",
              lang: i18n.language.slice(0, 2),
            },
            (user) => user && latest.current(user),
          )
        }
      >
        {t("auth.telegramButton")}
      </Button>
      {failed && (
        <p role="alert" className="text-xs text-destructive">
          {t("auth.telegramUnavailable")}
        </p>
      )}
    </div>
  );
}
