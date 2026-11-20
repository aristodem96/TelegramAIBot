import { useMutation } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { Link, useNavigate } from "react-router-dom";

import { usePublicPath } from "@/lib/usePublicPath";

import { ApiError, errorMessage } from "@/api/errors";
import { loginWithGoogle, loginWithTelegram, login } from "@/auth/store";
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

export function LoginPage() {
  const { t } = useTranslation();
  const to = usePublicPath();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  // On success the auth state changes and the router leaves this page.
  const navigate = useNavigate();
  const mutation = useMutation({
    mutationFn: () => login(email, password),
    onError: (error) => {
      // A registration waiting for the code (ADR-053): the server sent a new letter, the code is entered there.
      if (error instanceof ApiError && error.code === "EMAIL_NOT_VERIFIED") {
        const pending = String(error.params.email ?? email);
        navigate(`/verify-email?email=${encodeURIComponent(pending)}`, { state: { sent: true } });
      }
    },
  });
  const telegram = useTelegramConfig().data;
  const viaTelegram = useMutation({
    mutationFn: (auth: Record<string, string | number>) =>
      loginWithTelegram(auth),
  });
  const google = useGoogleConfig().data;
  const viaGoogle = useMutation({
    mutationFn: (credential: string) => loginWithGoogle(credential),
  });
  const viaButton = (google?.enabled && google.client_id) || (telegram?.enabled && telegram.bot_id);
  const error = mutation.error ?? viaTelegram.error ?? viaGoogle.error;

  function submit(e: FormEvent) {
    e.preventDefault();
    mutation.mutate();
  }

  return (
    <AuthLayout>
      <Card className="w-full max-w-sm">
        <CardHeader>
          <h1 className="text-xl leading-none font-semibold">{t("auth.loginTitle")}</h1>
          <CardDescription>{t("auth.loginSubtitle")}</CardDescription>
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
                autoComplete="current-password"
                required
                value={password}
                onChange={(e) => setPassword(e.target.value)}
              />
              <Link to="/forgot-password" className="self-end text-xs text-muted-foreground hover:underline">
                {t("auth.forgot")}
              </Link>
            </div>
            <Button type="submit" disabled={mutation.isPending}>
              {t("auth.submitLogin")}
            </Button>
            {viaButton && (
              <p className="text-center text-xs text-muted-foreground">
                {t("auth.or")}
              </p>
            )}
            {google?.enabled && google.client_id && (
              <GoogleLoginButton
                clientId={google.client_id}
                onCredential={(credential) => viaGoogle.mutate(credential)}
              />
            )}
            {telegram?.enabled && telegram.bot_id && (
              <TelegramLoginButton
                botId={telegram.bot_id}
                onAuth={(data) => viaTelegram.mutate(data)}
              />
            )}
            <p className="text-center text-sm text-muted-foreground">
              {t("auth.noAccount")}{" "}
              <Link
                to={to("register")}
                className="font-medium text-primary hover:underline"
              >
                {t("auth.toRegister")}
              </Link>
            </p>
          </form>
        </CardContent>
      </Card>
    </AuthLayout>
  );
}
