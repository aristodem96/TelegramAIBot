import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef } from "react";

import { api, unwrap } from "@/api/client";
import type { components } from "@/api/schema";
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

let counter = 0;

/** The official "Log in with Telegram" button (a script from telegram.org that draws an iframe and calls us back with
 * the signed data). The server checks the signature: nothing the widget says is trusted here. */
export function TelegramLoginButton({
  botUsername,
  onAuth,
}: {
  botUsername: string;
  onAuth: (data: TelegramAuth) => void;
}) {
  const host = useRef<HTMLDivElement>(null);
  const latest = useRef(onAuth);
  latest.current = onAuth;

  useEffect(() => {
    const node = host.current;
    if (!node) return;
    const name = `onTelegramAuth${++counter}`;
    const w = window as unknown as Record<string, unknown>;
    w[name] = (user: TelegramAuth) => latest.current(user);
    const script = document.createElement("script");
    script.src = "https://telegram.org/js/telegram-widget.js?22";
    script.async = true;
    script.dataset.telegramLogin = botUsername;
    script.dataset.size = "large";
    script.dataset.lang = i18n.language.slice(0, 2);
    script.dataset.onauth = `${name}(user)`;
    node.appendChild(script);
    return () => {
      delete w[name];
      node.replaceChildren();
    };
  }, [botUsername]);

  return (
    <div
      ref={host}
      className="flex min-h-12 justify-center"
      data-testid="telegram-login"
    />
  );
}
