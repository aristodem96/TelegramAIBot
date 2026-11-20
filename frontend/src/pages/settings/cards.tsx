import { Monitor, Moon, Sun } from "lucide-react";
import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import { errorMessage } from "@/api/errors";
import { useAuth } from "@/auth/store";
import { GoogleLoginButton, useGoogleConfig } from "@/auth/google";
import { TelegramLoginButton, useTelegramConfig } from "@/auth/telegram";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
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
import { Select } from "@/components/ui/select";
import { LANGUAGES, setLanguage, type LanguageCode } from "@/i18n";
import { formatDateTime } from "@/lib/format";
import { getTheme, setTheme, type Theme } from "@/lib/theme";
import { timeZones } from "@/pages/campaigns/state";
import { useAutoLeave } from "@/pages/chats/queries";
import { knownTimeZone } from "@/pages/interaction/state";

import {
  useLinkGoogle,
  useLinkTelegram,
  useSetTimezone,
  useUnlinkGoogle,
  useUnlinkTelegram,
} from "./queries";

function Row({
  label,
  children,
}: {
  label: string;
  children: React.ReactNode;
}) {
  return (
    <div className="flex flex-col gap-0.5 sm:flex-row sm:gap-4">
      <dt className="text-muted-foreground sm:w-40">{label}</dt>
      <dd className="min-w-0 break-words">{children}</dd>
    </div>
  );
}

export function ProfileCard() {
  const { t } = useTranslation();
  const { user } = useAuth();
  if (!user) return null;
  return (
    <Card>
      <CardHeader>
        <CardTitle>{t("settings.profileTitle")}</CardTitle>
      </CardHeader>
      <CardContent>
        <dl className="flex flex-col gap-2 text-sm">
          <Row label={t("settings.email")}>{user.email ?? "—"}</Row>
          <Row label={t("settings.role")}>
            <Badge variant={user.role === "user" ? "muted" : "default"}>
              {t(`settings.roles.${user.role}`)}
            </Badge>
          </Row>
          <Row label={t("settings.registered")}>
            {formatDateTime(user.created_at)}
          </Row>
          <Row label={t("settings.lastLogin")}>
            {formatDateTime(user.last_login_at)}
          </Row>
        </dl>
      </CardContent>
    </Card>
  );
}

const THEMES: {
  value: Theme;
  icon: typeof Sun;
  label: "themeLight" | "themeDark" | "themeSystem";
}[] = [
  { value: "light", icon: Sun, label: "themeLight" },
  { value: "dark", icon: Moon, label: "themeDark" },
  { value: "system", icon: Monitor, label: "themeSystem" },
];

/** Language and theme live in this browser (they are not part of the account). */
export function InterfaceCard() {
  const { t, i18n } = useTranslation();
  const [theme, setCurrent] = useState<Theme>(getTheme);
  return (
    <Card>
      <CardHeader>
        <CardTitle>{t("settings.interfaceTitle")}</CardTitle>
        <CardDescription>{t("settings.interfaceDescription")}</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        <div className="flex flex-col gap-1 sm:max-w-xs">
          <Label htmlFor="s-language">{t("common.language")}</Label>
          <Select
            id="s-language"
            value={i18n.language}
            onChange={(e) => void setLanguage(e.target.value as LanguageCode)}
          >
            {LANGUAGES.map((l) => (
              <option key={l.code} value={l.code}>
                {l.label}
              </option>
            ))}
          </Select>
        </div>
        <fieldset className="flex flex-col gap-1">
          <legend className="mb-1 text-sm font-medium">
            {t("common.theme")}
          </legend>
          <div role="radiogroup" className="flex flex-wrap gap-2">
            {THEMES.map(({ value, icon: Icon, label }) => (
              <Button
                key={value}
                type="button"
                role="radio"
                aria-checked={theme === value}
                variant={theme === value ? "default" : "outline"}
                size="sm"
                onClick={() => {
                  setTheme(value);
                  setCurrent(value);
                }}
              >
                <Icon />
                {t(`common.${label}`)}
              </Button>
            ))}
          </div>
        </fieldset>
      </CardContent>
    </Card>
  );
}

/** The zone new campaigns and interaction groups start with; each of them can still use its own. */
export function TimezoneCard() {
  const { t } = useTranslation();
  const { user } = useAuth();
  const save = useSetTimezone();
  const zones = useMemo(timeZones, []);
  const device = useMemo(
    () => Intl.DateTimeFormat().resolvedOptions().timeZone,
    [],
  );
  const [value, setValue] = useState(user?.timezone ?? "UTC");
  const current = user?.timezone ?? "UTC";
  const valid = knownTimeZone(value);
  const now = valid
    ? new Intl.DateTimeFormat(undefined, {
        timeStyle: "short",
        timeZone: value.trim(),
      }).format(new Date())
    : null;
  return (
    <Card>
      <CardHeader>
        <CardTitle>{t("settings.timezoneTitle")}</CardTitle>
        <CardDescription>{t("settings.timezoneDescription")}</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        <div className="flex flex-col gap-1 sm:max-w-sm">
          <Label htmlFor="s-tz">{t("settings.timezone")}</Label>
          <Input
            id="s-tz"
            list="s-tz-list"
            value={value}
            aria-invalid={valid ? undefined : true}
            onChange={(e) => setValue(e.target.value)}
          />
          <datalist id="s-tz-list">
            {zones.map((z) => (
              <option key={z} value={z} />
            ))}
          </datalist>
          <p className="text-xs text-muted-foreground">
            {valid
              ? t("settings.timezoneNow", { time: now })
              : t("settings.timezoneUnknown")}
          </p>
        </div>
        {save.error && <Alert>{errorMessage(t, save.error)}</Alert>}
        {save.isSuccess && value.trim() === current && (
          <p role="status" className="text-sm text-primary">
            {t("settings.saved")}
          </p>
        )}
        <div className="flex flex-wrap gap-2">
          <Button
            disabled={!valid || value.trim() === current || save.isPending}
            onClick={() => save.mutate(value.trim())}
          >
            {t("common.save")}
          </Button>
          {device && device !== value.trim() && (
            <Button
              type="button"
              variant="outline"
              onClick={() => setValue(device)}
            >
              {t("settings.useDevice", { zone: device })}
            </Button>
          )}
        </div>
      </CardContent>
    </Card>
  );
}

/** ADR-021: leaving groups where writing is forbidden happens only when the owner turned it on. */
export function SafetyCard() {
  const { t } = useTranslation();
  const { user } = useAuth();
  const setting = useAutoLeave();
  return (
    <Card>
      <CardHeader>
        <CardTitle>{t("settings.safetyTitle")}</CardTitle>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        <label className="flex items-start gap-3 text-sm">
          <input
            type="checkbox"
            className="mt-0.5 size-4 accent-primary"
            checked={user?.auto_leave_forbidden_chats ?? false}
            disabled={!user || setting.isPending}
            onChange={(e) => setting.mutate(e.target.checked)}
          />
          <span>
            <span className="font-medium">{t("chats.autoLeave")}</span>
            <span className="block text-xs text-muted-foreground">
              {t("chats.autoLeaveHint")}
            </span>
          </span>
        </label>
        {setting.error && <Alert>{errorMessage(t, setting.error)}</Alert>}
      </CardContent>
    </Card>
  );
}

/** Link a Telegram account to log in with it (ADR-030); the widget is shown only when the server has a login bot. */
export function TelegramCard() {
  const { t } = useTranslation();
  const { user } = useAuth();
  const config = useTelegramConfig().data;
  const link = useLinkTelegram();
  const unlink = useUnlinkTelegram();
  if (!user || !config?.enabled) return null;
  const error = link.error ?? unlink.error;
  return (
    <Card>
      <CardHeader>
        <CardTitle>{t("settings.telegramTitle")}</CardTitle>
        <CardDescription>{t("settings.telegramDescription")}</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        {error != null && <Alert>{errorMessage(t, error)}</Alert>}
        {user.telegram_linked ? (
          <div className="flex flex-wrap items-center gap-3 text-sm">
            <Badge variant="success">{t("settings.telegramLinked")}</Badge>
            <Button
              variant="outline"
              size="sm"
              disabled={unlink.isPending}
              onClick={() => unlink.mutate()}
            >
              {t("settings.telegramUnlink")}
            </Button>
            {!user.email_login && !user.google_linked && (
              <span className="text-xs text-muted-foreground">
                {t("settings.telegramOnly")}
              </span>
            )}
          </div>
        ) : (
          config.bot_id && (
            <TelegramLoginButton
              botId={config.bot_id}
              onAuth={(data) => link.mutate(data)}
            />
          )
        )}
      </CardContent>
    </Card>
  );
}

/** Link a Google account to log in with it (ADR-059); shown only when the server has a Google client id. */
export function GoogleCard() {
  const { t } = useTranslation();
  const { user } = useAuth();
  const config = useGoogleConfig().data;
  const link = useLinkGoogle();
  const unlink = useUnlinkGoogle();
  if (!user || !config?.enabled || !config.client_id) return null;
  const error = link.error ?? unlink.error;
  return (
    <Card>
      <CardHeader>
        <CardTitle>{t("settings.googleTitle")}</CardTitle>
        <CardDescription>{t("settings.googleDescription")}</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        {error != null && <Alert>{errorMessage(t, error)}</Alert>}
        {user.google_linked ? (
          <div className="flex flex-wrap items-center gap-3 text-sm">
            <Badge variant="success">{t("settings.googleLinked")}</Badge>
            <Button
              variant="outline"
              size="sm"
              disabled={unlink.isPending}
              onClick={() => unlink.mutate()}
            >
              {t("settings.telegramUnlink")}
            </Button>
            {!user.email_login && !user.telegram_linked && (
              <span className="text-xs text-muted-foreground">
                {t("settings.googleOnly")}
              </span>
            )}
          </div>
        ) : (
          <GoogleLoginButton
            clientId={config.client_id}
            onCredential={(credential) => link.mutate(credential)}
          />
        )}
      </CardContent>
    </Card>
  );
}
