import { useMutation } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";

import { errorMessage } from "@/api/errors";
import { changePassword, useAuth } from "@/auth/store";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";

import {
  InterfaceCard,
  ProfileCard,
  SafetyCard,
  GoogleCard,
  TelegramCard,
  TimezoneCard,
} from "./settings/cards";

const PASSWORD_MIN = 8;

export function SettingsPage() {
  const { t } = useTranslation();
  const { user } = useAuth();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const mutation = useMutation({
    mutationFn: () => changePassword(current, next),
    onSuccess: () => {
      setCurrent("");
      setNext("");
    },
  });

  function submit(e: FormEvent) {
    e.preventDefault();
    mutation.mutate();
  }

  return (
    <div className="flex flex-col gap-6">
      <h1 className="text-2xl font-semibold">{t("settings.title")}</h1>
      <div className="grid max-w-3xl gap-6">
        <ProfileCard />
        <InterfaceCard />
        <TimezoneCard />
        <SafetyCard />
        <GoogleCard />
        <TelegramCard />
      </div>
      {user?.email_login !== false && (
        <Card className="max-w-3xl">
          <CardHeader>
            <CardTitle>{t("settings.passwordTitle")}</CardTitle>
            <CardDescription>
              {t("settings.passwordDescription")}
            </CardDescription>
          </CardHeader>
          <CardContent>
            <form onSubmit={submit} className="flex flex-col gap-4">
              {mutation.error && (
                <Alert>{errorMessage(t, mutation.error)}</Alert>
              )}
              {mutation.isSuccess && (
                <p role="status" className="text-sm text-primary">
                  {t("settings.passwordChanged")}
                </p>
              )}
              <div className="flex flex-col gap-2">
                <Label htmlFor="current">{t("settings.currentPassword")}</Label>
                <Input
                  id="current"
                  type="password"
                  autoComplete="current-password"
                  required
                  value={current}
                  onChange={(e) => setCurrent(e.target.value)}
                />
              </div>
              <div className="flex flex-col gap-2">
                <Label htmlFor="new">{t("settings.newPassword")}</Label>
                <Input
                  id="new"
                  type="password"
                  autoComplete="new-password"
                  required
                  minLength={PASSWORD_MIN}
                  value={next}
                  onChange={(e) => setNext(e.target.value)}
                />
                <p className="text-xs text-muted-foreground">
                  {t("auth.passwordHint", { min: PASSWORD_MIN })}
                </p>
              </div>
              <Button type="submit" disabled={mutation.isPending}>
                {t("settings.changePassword")}
              </Button>
            </form>
          </CardContent>
        </Card>
      )}
    </div>
  );
}
