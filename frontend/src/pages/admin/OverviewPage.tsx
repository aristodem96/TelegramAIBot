import { Loader2 } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";

import { errorMessage } from "@/api/errors";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Select } from "@/components/ui/select";
import { formatDateTime, formatDay, formatNumber } from "@/lib/format";
import { Section } from "@/pages/analytics/common";
import { SeriesChart } from "@/pages/analytics/SeriesChart";
import { formatRate, StatTile } from "@/pages/analytics/StatTile";

import { ClientsDialog, QueueDialog } from "./SystemDetails";

import {
  useAiStats,
  useErrorsStats,
  useFinanceStats,
  useSystemStats,
  useTelegramStats,
  useUsersStats,
} from "./queries";

const usd = (value: number) =>
  `$${formatNumber(Math.round(value * 100) / 100)}`;
const usd4 = (value: number) => `$${value.toFixed(value < 1 ? 4 : 2)}`;

/** A small chart of one value per day: a title with the total, columns on a baseline, the first / last day and the
 * peak below. The numbers are in each column's tooltip and in the label for screen readers. */
function MiniBars({
  points,
  label,
  format = formatNumber,
}: {
  points: { day: string; value: number }[];
  label: string;
  format?: (v: number) => string;
}) {
  const { t } = useTranslation();
  const total = points.reduce((sum, p) => sum + p.value, 0);
  const max = Math.max(0, ...points.map((p) => p.value));
  const peak = points.find((p) => p.value === max);
  return (
    <div className="flex flex-col gap-1">
      <div className="flex items-baseline justify-between gap-2 text-sm">
        <span className="font-medium">{label}</span>
        <span className="text-muted-foreground">
          {t("admin.overview.chartTotal", { value: format(total) })}
        </span>
      </div>
      {total === 0 ? (
        <p className="rounded-lg border border-dashed py-4 text-center text-xs text-muted-foreground">
          {t("admin.overview.chartEmpty")}
        </p>
      ) : (
        <>
          <div
            role="img"
            aria-label={`${label}: ${format(total)}`}
            className="flex h-20 items-end gap-0.5 border-b"
          >
            {points.map((p) => (
              <div
                key={p.day}
                title={`${formatDay(p.day)}: ${format(p.value)}`}
                className={`max-w-6 flex-1 rounded-t-[3px] ${p.value ? "bg-primary/70" : "bg-transparent"}`}
                style={{
                  height: `${max ? Math.max(p.value ? 6 : 0, (p.value / max) * 100) : 0}%`,
                }}
              />
            ))}
          </div>
          <div className="flex justify-between text-xs text-muted-foreground">
            <span>{formatDay(points[0].day)}</span>
            {peak && (
              <span>
                {t("admin.overview.chartPeak", {
                  day: formatDay(peak.day),
                  value: format(max),
                })}
              </span>
            )}
            <span>{formatDay(points[points.length - 1].day)}</span>
          </div>
        </>
      )}
    </div>
  );
}

function Loading({ error, pending }: { error: unknown; pending: boolean }) {
  const { t } = useTranslation();
  if (error) return <Alert>{errorMessage(t, error)}</Alert>;
  return pending ? (
    <Loader2 className="size-4 animate-spin" aria-label={t("common.loading")} />
  ) : null;
}

const grid = "grid gap-3 sm:grid-cols-2 lg:grid-cols-4";
const th = "px-3 py-2 font-medium";

function SystemSection() {
  const { t } = useTranslation();
  const q = useSystemStats();
  const s = q.data;
  const unknown = "—";
  const [opened, setOpened] = useState<"queue" | "clients" | null>(null);
  const close = (open: boolean) => !open && setOpened(null);
  // The accounts may be spread over several worker processes (ADR-068): the tile says how many answer.
  const processes = s?.worker_processes ?? 1;
  return (
    <Section
      title={t("admin.overview.system")}
      hint={t("admin.overview.systemHint")}
    >
      <Loading error={q.error} pending={q.isPending} />
      {s && (
        <>
          <div className={grid}>
            <StatTile
              label={t("admin.overview.worker")}
              value={
                s.worker_alive == null
                  ? unknown
                  : s.worker_alive
                    ? t("admin.overview.running")
                    : processes > 1 && (s.worker_processes_alive ?? 0) > 0
                      ? t("admin.overview.workerPartial", { alive: s.worker_processes_alive, total: processes })
                      : t("admin.overview.stopped")
              }
              hint={processes > 1 ? t("admin.overview.workerProcesses", { count: processes }) : undefined}
              tone={s.worker_alive === false ? "danger" : undefined}
            />
            <StatTile
              label={t("admin.overview.queue")}
              value={s.queue_length ?? unknown}
              hint={t("admin.overview.queueHint")}
              onClick={() => setOpened("queue")}
            />
            <StatTile
              label={t("admin.overview.clients")}
              value={s.connected_clients ?? unknown}
              hint={t("admin.overview.clientsHint")}
              onClick={() => setOpened("clients")}
            />
            <StatTile
              label={t("admin.overview.overdue")}
              value={s.overdue_sends}
              hint={t("admin.overview.overdueHint")}
              tone={s.overdue_sends > 0 ? "danger" : undefined}
            />
            <StatTile
              label={t("admin.overview.serviceErrors")}
              value={s.service_errors_24h}
              hint={t("admin.overview.serviceErrorsHint")}
              tone={s.service_errors_24h > 0 ? "danger" : undefined}
            />
          </div>
          <div className="flex flex-wrap items-center gap-2 text-sm">
            {s.maintenance && (
              <Badge variant="warning">{t("admin.overview.maintenance")}</Badge>
            )}
            <span className="text-muted-foreground">
              {t("admin.overview.problems")}:
            </span>
            {s.open_problems.length === 0 ? (
              <span>{t("admin.overview.noProblems")}</span>
            ) : (
              s.open_problems.map((p) => (
                <Badge key={p.type} variant="muted">
                  {p.type.replaceAll("_", " ")}: {p.count}
                </Badge>
              ))
            )}
          </div>
        </>
      )}
      <QueueDialog open={opened === "queue"} onOpenChange={close} processes={processes} />
      <ClientsDialog open={opened === "clients"} onOpenChange={close} processes={processes} />
    </Section>
  );
}

function UsersSection({ days }: { days: number }) {
  const { t } = useTranslation();
  const q = useUsersStats(days);
  const s = q.data;
  return (
    <Section title={t("admin.overview.users")}>
      <Loading error={q.error} pending={q.isPending} />
      {s && (
        <>
          <div className={grid}>
            <StatTile
              label={t("admin.overview.total")}
              value={s.total}
              to="/admin/users"
            />
            <StatTile label={t("admin.overview.new")} value={s.new} />
            <StatTile
              label={t("admin.overview.active24")}
              value={s.active_24h}
              hint={t("admin.overview.active7", { count: s.active_7d })}
            />
            <StatTile
              label={t("admin.overview.blocked")}
              value={s.blocked}
              to="/admin/users?status=blocked"
            />
          </div>
          <ul className="flex flex-wrap gap-2 text-sm">
            {s.subscriptions.map((x) => (
              <li key={x.state}>
                <Badge variant="muted">
                  {t(`billing.state.${x.state}`)}: {x.users}
                </Badge>
              </li>
            ))}
          </ul>
          <MiniBars
            label={t("admin.overview.registrations")}
            points={s.registrations.map((r) => ({
              day: r.day,
              value: r.count,
            }))}
          />
        </>
      )}
    </Section>
  );
}

function FinanceSection({ days }: { days: number }) {
  const { t } = useTranslation();
  const q = useFinanceStats(days);
  const s = q.data;
  return (
    <Section title={t("admin.overview.finance")}>
      <Loading error={q.error} pending={q.isPending} />
      {s && (
        <>
          <div className={grid}>
            <StatTile
              label={t("admin.overview.revenue")}
              value={usd(s.paid_total)}
              hint={t("admin.overview.payments", { count: s.paid_count })}
            />
            <StatTile
              label="MRR"
              value={usd(s.mrr)}
              hint={t("admin.overview.mrrHint")}
            />
            <StatTile
              label={t("admin.overview.newPayers")}
              value={s.new_payers}
              hint={t("admin.overview.renewals", { count: s.renewals })}
            />
            <StatTile
              label={t("admin.overview.churned")}
              value={s.churned}
              hint={t("admin.overview.churnedHint")}
            />
          </div>
          <MiniBars
            label={t("admin.overview.revenue")}
            format={usd}
            points={s.revenue.map((r) => ({ day: r.day, value: r.amount }))}
          />
          <div className="overflow-x-auto rounded-xl border">
            <table className="w-full text-sm">
              <thead className="bg-muted/50 text-left text-xs text-muted-foreground">
                <tr>
                  <th className={th}>{t("admin.users.plan")}</th>
                  <th className={`${th} text-right`}>
                    {t("admin.overview.subscribers")}
                  </th>
                  <th className={`${th} text-right`}>
                    {t("admin.overview.revenue")}
                  </th>
                </tr>
              </thead>
              <tbody className="divide-y">
                {s.by_plan.map((p) => (
                  <tr key={p.code}>
                    <td className="px-3 py-2">{p.name}</td>
                    <td className="px-3 py-2 text-right tabular-nums">
                      {p.subscribers}
                    </td>
                    <td className="px-3 py-2 text-right tabular-nums">
                      {usd(p.revenue)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <h3 className="text-sm font-medium">
            {t("admin.overview.recentPayments")}
          </h3>
          {s.recent.length === 0 ? (
            <p className="text-sm text-muted-foreground">
              {t("admin.overview.noPayments")}
            </p>
          ) : (
            <ul className="max-h-72 divide-y overflow-y-auto rounded-xl border text-sm">
              {s.recent.map((p) => (
                <li
                  key={p.id}
                  className="flex flex-wrap items-center gap-x-3 gap-y-1 px-3 py-2"
                >
                  <span className="w-36 text-muted-foreground">
                    {formatDateTime(p.paid_at ?? p.created_at)}
                  </span>
                  <Link
                    to={`/admin/users/${p.user_id}`}
                    className="hover:underline"
                  >
                    {p.user_email ?? `#${p.user_id}`}
                  </Link>
                  <span>{p.plan_code}</span>
                  <span className="tabular-nums">
                    {usd(p.amount)} {p.currency}
                  </span>
                  <Badge
                    variant={
                      p.status === "paid"
                        ? "success"
                        : p.status === "pending"
                          ? "warning"
                          : "muted"
                    }
                  >
                    {t(`admin.overview.payment.${p.status}`)}
                  </Badge>
                </li>
              ))}
            </ul>
          )}
        </>
      )}
    </Section>
  );
}

function TelegramSection({ days }: { days: number }) {
  const { t } = useTranslation();
  const q = useTelegramStats(days);
  const s = q.data;
  const count = (list: { status: string; count: number }[], status: string) =>
    list.find((x) => x.status === status)?.count ?? 0;
  return (
    <Section title="Telegram">
      <Loading error={q.error} pending={q.isPending} />
      {s && (
        <>
          <div className={grid}>
            <StatTile
              label={t("admin.overview.accounts")}
              value={s.accounts}
              to="/admin/moderation/accounts"
              hint={["active", "paused", "dead", "disconnected"]
                .map((x) => `${t(`status.${x}`)} ${count(s.by_status, x)}`)
                .join(" · ")}
            />
            <StatTile
              label="Premium"
              value={s.premium}
              hint={t("admin.overview.limited", { count: s.spam_limited })}
            />
            <StatTile
              label={t("admin.overview.chats")}
              value={s.chats_in_pool}
              hint={t("admin.overview.campaigns", {
                count: s.active_campaigns,
              })}
            />
            <StatTile
              label={t("admin.overview.successRate")}
              value={formatRate(s.success_rate)}
              hint={t("admin.overview.perDay", { count: s.per_day })}
            />
          </div>
          <SeriesChart
            bucket="day"
            points={s.series.map((p) => ({
              t: p.day,
              sent: p.sent,
              failed: p.failed,
              skipped: 0,
            }))}
            busy={q.isFetching}
          />
        </>
      )}
    </Section>
  );
}

function ErrorsSection({ days }: { days: number }) {
  const { t } = useTranslation();
  const q = useErrorsStats(days);
  const s = q.data;
  return (
    <Section
      title={t("admin.overview.errors")}
      hint={
        s ? t("admin.overview.failedTotal", { count: s.failed }) : undefined
      }
    >
      <Loading error={q.error} pending={q.isPending} />
      {s && s.failed === 0 && (
        <p className="text-sm text-muted-foreground">
          {t("admin.overview.noErrors")}
        </p>
      )}
      {s && s.failed > 0 && (
        <>
          <div className="grid gap-4 lg:grid-cols-3">
            <div>
              <h3 className="mb-1 text-sm font-medium">
                {t("admin.overview.topCodes")}
              </h3>
              <ul className="max-h-64 divide-y overflow-y-auto rounded-xl border text-sm">
                {s.top_codes.map((c) => (
                  <li
                    key={c.code}
                    className="flex justify-between gap-2 px-3 py-1.5"
                  >
                    <Link
                      to={`/admin/moderation/publications?error=${c.code}`}
                      className="font-mono text-xs hover:underline"
                    >
                      {c.code}
                    </Link>
                    <span className="tabular-nums">{c.count}</span>
                  </li>
                ))}
              </ul>
            </div>
            <div>
              <h3 className="mb-1 text-sm font-medium">
                {t("admin.overview.topUsers")}
              </h3>
              <ul className="max-h-64 divide-y overflow-y-auto rounded-xl border text-sm">
                {s.top_users.map((u) => (
                  <li
                    key={u.user_id}
                    className="flex justify-between gap-2 px-3 py-1.5"
                  >
                    <Link
                      to={`/admin/users/${u.user_id}`}
                      className="truncate hover:underline"
                    >
                      {u.email ?? `#${u.user_id}`}
                    </Link>
                    <span className="tabular-nums whitespace-nowrap">
                      <span className="text-destructive">{u.failed}</span> /{" "}
                      {u.sent}
                    </span>
                  </li>
                ))}
              </ul>
            </div>
            <div>
              <h3 className="mb-1 text-sm font-medium">
                {t("admin.overview.topAccounts")}
              </h3>
              <ul className="max-h-64 divide-y overflow-y-auto rounded-xl border text-sm">
                {s.top_accounts.map((a) => (
                  <li
                    key={a.account_id}
                    className="flex justify-between gap-2 px-3 py-1.5"
                  >
                    <Link
                      to={`/admin/moderation/accounts/${a.account_id}`}
                      className="truncate hover:underline"
                    >
                      {a.name}{" "}
                      <span className="text-muted-foreground">
                        {a.owner_email}
                      </span>
                    </Link>
                    <span className="tabular-nums text-destructive">
                      {a.failed}
                    </span>
                  </li>
                ))}
              </ul>
            </div>
          </div>
          <Link
            to="/admin/moderation/publications?status=failed"
            className="w-fit text-sm text-primary hover:underline"
          >
            {t("admin.overview.allFailed")}
          </Link>
        </>
      )}
    </Section>
  );
}

function AiSection({ days }: { days: number }) {
  const { t } = useTranslation();
  const q = useAiStats(days);
  const s = q.data;
  return (
    <Section
      title="AI"
      hint={s ? t("admin.overview.aiHint", { model: s.model }) : undefined}
    >
      <Loading error={q.error} pending={q.isPending} />
      {s && (
        <>
          <div className={grid}>
            <StatTile
              label={t("admin.overview.aiRequests")}
              value={s.requests}
              hint={s.by_kind.map((k) => `${k.kind} ${k.requests}`).join(" · ")}
            />
            <StatTile
              label={t("admin.overview.aiCost")}
              value={usd4(s.cost)}
              hint={t("admin.overview.aiEstimate")}
            />
            <StatTile
              label={t("admin.overview.aiIn")}
              value={s.input_tokens}
              hint={t("admin.overview.aiCache", {
                read: formatNumber(s.cache_read_tokens),
                write: formatNumber(s.cache_write_tokens),
              })}
            />
            <StatTile
              label={t("admin.overview.aiOut")}
              value={s.output_tokens}
            />
          </div>
          <MiniBars
            label={t("admin.overview.aiCost")}
            format={usd4}
            points={s.series.map((p) => ({ day: p.day, value: p.cost }))}
          />
          {s.top_users.length > 0 && (
            <ul className="max-h-64 divide-y overflow-y-auto rounded-xl border text-sm">
              {s.top_users.map((u) => (
                <li
                  key={u.user_id}
                  className="flex flex-wrap justify-between gap-2 px-3 py-1.5"
                >
                  <Link
                    to={`/admin/users/${u.user_id}`}
                    className="hover:underline"
                  >
                    {u.email ?? `#${u.user_id}`}
                  </Link>
                  <span className="tabular-nums text-muted-foreground">
                    {t("admin.overview.aiRow", {
                      requests: u.requests,
                      tokens: formatNumber(u.tokens),
                    })}{" "}
                    · <span className="text-foreground">{usd4(u.cost)}</span>
                  </span>
                </li>
              ))}
            </ul>
          )}
        </>
      )}
    </Section>
  );
}

/** The whole service at a glance (docs/modules/admin.md, section 1): every block loads on its own. */
export function OverviewPage() {
  const { t } = useTranslation();
  const [days, setDays] = useState(30);
  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center gap-2">
        <label htmlFor="ov-days" className="text-sm text-muted-foreground">
          {t("admin.overview.period")}
        </label>
        <Select
          id="ov-days"
          className="w-44"
          value={days}
          onChange={(e) => setDays(Number(e.target.value))}
        >
          {[1, 7, 30, 90].map((d) => (
            <option key={d} value={d}>
              {t("admin.overview.lastDays", { count: d })}
            </option>
          ))}
        </Select>
      </div>
      <SystemSection />
      <UsersSection days={days} />
      <FinanceSection days={days} />
      <TelegramSection days={days} />
      <ErrorsSection days={days} />
      <AiSection days={days} />
    </div>
  );
}
