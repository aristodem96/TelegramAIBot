import { useMutation } from "@tanstack/react-query";
import { useRef, useState, type FormEvent, type ReactNode } from "react";
import { Trans, useTranslation } from "react-i18next";
import { Link, useNavigate } from "react-router-dom";

import { usePublicPath } from "@/lib/usePublicPath";

import { errorMessage } from "@/api/errors";
import { loginWithGoogle, loginWithTelegram, register } from "@/auth/store";
import { GoogleLoginButton, useGoogleConfig } from "@/auth/google";
import { TelegramLoginButton, useTelegramConfig } from "@/auth/telegram";
import { AuthLayout } from "@/components/AuthLayout";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
} from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";

// Must match the backend (services/auth.py PASSWORD_MIN); the server stays the authority.
const PASSWORD_MIN = 8;

export function RegisterPage() {
  const { t } = useTranslation();
  const to = usePublicPath();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [terms, setTerms] = useState(false);
  const [termsNudge, setTermsNudge] = useState(false);
  const termsBox = useRef<HTMLInputElement>(null);
  const pointToTerms = () => {
    setTermsNudge(true);
    termsBox.current?.focus();
  };
  const navigate = useNavigate();
  // With e-mail confirmation (ADR-053) the next step is the code from the letter; otherwise the session starts.
  const mutation = useMutation({
    mutationFn: () => register(email, password, terms),
    onSuccess: (pending) => {
      if (pending) navigate(`/verify-email?email=${encodeURIComponent(pending)}`, { state: { sent: true } });
    },
  });
  const telegram = useTelegramConfig().data;
  const viaTelegram = useMutation({
    mutationFn: (auth: Record<string, string | number>) =>
      loginWithTelegram(auth, true),
  });
  const google = useGoogleConfig().data;
  const viaGoogle = useMutation({
    mutationFn: (credential: string) => loginWithGoogle(credential, true),
  });
  const withGoogle = Boolean(google?.enabled && google.client_id);
  const withTelegram = Boolean(telegram?.enabled && telegram.bot_id);
  const error = mutation.error ?? viaTelegram.error ?? viaGoogle.error;

  function submit(e: FormEvent) {
    e.preventDefault();
    mutation.mutate();
  }

  return (
    <AuthLayout>
      <Card className="w-full max-w-sm">
        <CardHeader>
          <h1 className="text-xl leading-none font-semibold">{t("auth.registerTitle")}</h1>
          <CardDescription>{t("auth.registerSubtitle")}</CardDescription>
        </CardHeader>
        <CardContent>
          <form onSubmit={submit} className="flex flex-col gap-4">
            {error && <Alert>{errorMessage(t, error)}</Alert>}
            <div className="flex flex-col gap-2">
              <Label htmlFor="email">{t("auth.email")}</Label>
              <Input
                id="email"
                type="email"
                autoComplete="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
              />
            </div>
            <div className="flex flex-col gap-2">
              <Label htmlFor="password">{t("auth.password")}</Label>
              <Input
                id="password"
                type="password"
                autoComplete="new-password"
                required
                minLength={PASSWORD_MIN}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
              />
              <p className="text-xs text-muted-foreground">
                {t("auth.passwordHint", { min: PASSWORD_MIN })}
              </p>
            </div>
            <label className="flex items-start gap-2 text-sm">
              <input
                ref={termsBox}
                type="checkbox"
                required
                checked={terms}
                onChange={(e) => setTerms(e.target.checked)}
                className="mt-0.5 size-4 accent-primary"
              />
              <span>
                <Trans
                  i18nKey="auth.acceptTerms"
                  components={{
                    terms: <Link to={to("terms")} target="_blank" className="underline underline-offset-4" />,
                    privacy: <Link to={to("privacy")} target="_blank" className="underline underline-offset-4" />,
                  }}
                />
              </span>
            </label>
            <Button type="submit" disabled={mutation.isPending}>
              {t("auth.submitRegister")}
            </Button>
            {(withGoogle || withTelegram) && (
              <>
                <p className="text-center text-xs text-muted-foreground">
                  {t("auth.or")}
                </p>
                {withGoogle && google?.client_id && (
                  <AfterTerms
                    accepted={terms}
                    label={t("auth.socialNeedsTerms")}
                    onBlocked={pointToTerms}
                  >
                    <GoogleLoginButton
                      clientId={google.client_id}
                      onCredential={(credential) => viaGoogle.mutate(credential)}
                    />
                  </AfterTerms>
                )}
                {withTelegram && telegram?.bot_id && (
                  <AfterTerms
                    accepted={terms}
                    label={t("auth.socialNeedsTerms")}
                    onBlocked={pointToTerms}
                  >
                    <TelegramLoginButton
                      botId={telegram.bot_id}
                      onAuth={(data) => viaTelegram.mutate(data)}
                    />
                  </AfterTerms>
                )}
                {!terms && (
                  <p
                    className={
                      termsNudge
                        ? "text-center text-xs font-medium text-destructive"
                        : "text-center text-xs text-muted-foreground"
                    }
                  >
                    {t("auth.socialNeedsTerms")}
                  </p>
                )}
              </>
            )}
            <p className="text-center text-sm text-muted-foreground">
              {t("auth.haveAccount")}{" "}
              <Link
                to={to("login")}
                className="font-medium text-primary hover:underline"
              >
                {t("auth.toLogin")}
              </Link>
            </p>
          </form>
        </CardContent>
      </Card>
    </AuthLayout>
  );
}

/** The Google / Telegram button is always visible; until the terms are accepted it is dimmed and a click on it only
 * points to the checkbox (Google's button is an iframe: its clicks cannot be stopped from inside). */
function AfterTerms({
  accepted,
  label,
  onBlocked,
  children,
}: {
  accepted: boolean;
  label: string;
  onBlocked: () => void;
  children: ReactNode;
}) {
  return (
    <div className="relative">
      <div className={accepted ? undefined : "pointer-events-none opacity-50"} aria-hidden={!accepted}>
        {children}
      </div>
      {!accepted && (
        <button
          type="button"
          aria-label={label}
          className="absolute inset-0 cursor-pointer"
          onClick={onBlocked}
        />
      )}
    </div>
  );
}
