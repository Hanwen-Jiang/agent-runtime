import React, { useEffect, useLayoutEffect, useRef, useState } from "react";
import { Activity, AlertTriangle, CheckCircle2, Coins, Search } from "lucide-react";
import { Badge } from "@/components/ui/badge-clean";
import { Card, CardContent, CardHeader } from "@/components/ui/card-clean";
import { EmptyState } from "@/components/ui/empty-state-clean";
import { SegmentedControl } from "@/components/ui/segmented-control-clean";
import { Select } from "@/components/ui/select-clean";
import { Loading, Skeleton } from "@/components/ui/skeleton-clean";
import { StatCard } from "@/components/ui/stat-card-clean";
import { TextField } from "@/components/ui/text-field-clean";
import { ThinkingLoader } from "@/components/ui/thinking-loader";
import { scoreForRun } from "./best-results.js";
import { EVALUATION_TYPES, evaluationScope, evaluationType, filterEvaluationArchive, matchesEvaluationType, runtimeRevision } from "./evaluation-info.js";
import { ExperimentsView } from "./experiments-view.jsx";
import { date, dollars, metricName, number, pct, scoreValue, sortRuns } from "./formatters.js";
import { afterResultLayout, resultFragmentTarget } from "./fragment-navigation.js";
import { reportRuns } from "./report-runs.js";
import { ResultAnalytics } from "./result-analytics.jsx";
import { readResultLocation, resultLocation } from "./result-location.js";
import { matchesRunSearch, runtimeEvidence } from "./runtime-identity.js";
import { RuntimeRouting, RuntimeSubject } from "./runtime-subject.jsx";
import { SelectionInfo } from "./selection-info.jsx";
import { SweCampaign } from "./swe-campaign.jsx";
import { campaignMemberIds, campaignMatches, separateCampaignRuns } from "./swe-campaigns.js";

function Stat({ value, label }) {
  return (
    <div className="stat">
      <b>{value}</b>
      <span>{label}</span>
    </div>
  );
}

export function EvaluationIdentity({ row, t }) {
  const type = evaluationType(row),
    scope = evaluationScope(row);
  const revision = runtimeRevision(row);
  const identity = runtimeEvidence(row);
  return (
    <>
      <dt>{t("评测类型", "Evaluation type")}</dt>
      <dd>{t(...EVALUATION_TYPES[type])}</dd>
      <dt>{t("执行范围", "Execution scope")}</dt>
      <dd>
        {scope === "component"
          ? t("组件评测", "Component evaluation")
          : scope === "end_to_end"
            ? t("端到端评测", "End-to-end evaluation")
            : t("未记录", "Unrecorded")}
      </dd>
      {identity && (
        <>
          <dt>{t("被测系统", "Evaluated system")}</dt>
          <dd>
            <RuntimeSubject row={row} t={t} />
          </dd>
        </>
      )}
      <RuntimeRouting row={row} t={t} />
      {type !== "model" &&
        (row.runtime_tree && !revision ? (
          <>
            <dt>{t("Runtime 源码树", "Runtime Git tree")}</dt>
            <dd>{row.runtime_tree}</dd>
          </>
        ) : (
          <>
            <dt>{t("Runtime 版本", "Runtime revision")}</dt>
            <dd>{identity?.version || revision || t("未记录", "Unrecorded")}</dd>
          </>
        ))}
      {row.comparison_id && (
        <>
          <dt>{t("对照实验", "Comparison")}</dt>
          <dd>{row.comparison_id}</dd>
        </>
      )}
    </>
  );
}

function Status({ r, t }) {
  if (r.source === "swe_progress" && r.status === "paused")
    return <Badge tone="warning" dot>{t("供应商额度中断 · 已暂停", "Provider quota interruption · Paused")}</Badge>;
  if (r.source === "swe_progress" && r.status === "awaiting_grade")
    return <Badge tone="neutral">{t("等待官方判分归档", "Awaiting official grading report")}</Badge>;
  if (r.source === "swe_progress" && r.status === "running")
    return <Badge tone="info" live>{t("补跑中", "Recovery running")}</Badge>;
  if (r.status === "incomplete")
    return <Badge tone="warning" dot>{t("尚未完成", "Incomplete")}</Badge>;
  if (r.provider_quota_interrupted_count > 0)
    return (
      <Badge tone="warning" dot>
        {r.graded_count === 0
          ? t("供应商额度中断", "Provider quota interruption")
          : t("供应商额度中断 · 部分评分", "Provider quota interruption · Partially graded")}
      </Badge>
    );
  if (r.source === "benchmark_artifacts" && r.suite === "swebench" && r.graded_count === 0 && r.finished)
    return <Badge tone="warning" dot>{t("运行结束 · 缺少判分", "Run ended · Grading missing")}</Badge>;

  const tone =
    r.valid === false
      ? "danger"
      : r.status === "running"
        ? "info"
        : r.status === "stalled"
          ? "warning"
          : r.status === "partial"
            ? "purple"
            : "success";

  return (
    <Badge tone={tone} live={r.status === "running"} dot={r.status === "stalled"}>
      {r.valid === false
        ? t("无效", "Invalid")
        : r.status === "running"
          ? t("运行中", "Running")
          : r.status === "stalled"
            ? t("长时间未更新", "Stalled")
            : r.status === "partial"
              ? t("部分判分", "Partially graded")
              : t("已完成", "Completed")}
    </Badge>
  );
}

function ArchiveExtras({ reports, t, lang }) {
  return (
    <>
      {(reports.tuning || []).length > 0 && (
        <details className="archive-extra">
          <summary>{t("调优对比与置信区间", "Tuning comparison & confidence intervals")}</summary>
          <div className="table-scroll">
            <table>
              <thead>
                <tr>
                  {[
                    t("运行", "Run"),
                    t("解决率", "Resolve rate"),
                    t("95% 区间", "95% interval"),
                    t("单题费用", "Cost / case"),
                    t("新增 / 回退", "Gained / lost"),
                  ].map((x) => (
                    <th key={x}>{x}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {reports.tuning.map((r) => (
                  <tr key={r.run_id}>
                    <td>
                      <strong>
                        <RuntimeSubject row={{ suite: "swebench", ...r }} t={t} /> · {r[`short_${lang}`] || r.run_id}{" "}
                        <SelectionInfo row={r} t={t} />
                      </strong>
                      <small>
                        {r.same_problems
                          ? t("相同题目", "Same problems")
                          : t("不同题目，谨慎比较", "Different problems")}
                      </small>
                    </td>
                    <td>
                      {pct(r.rate)}
                      <small>
                        {r.resolved} / {r.selected}
                      </small>
                    </td>
                    <td>
                      {pct(r.low)}–{pct(r.high)}
                    </td>
                    <td>{dollars(r.per_problem_usd)}</td>
                    <td>
                      {r.gained ?? "—"} / {r.lost ?? "—"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      )}
      {Object.keys(reports.failures || {}).length > 0 && (
        <details className="archive-extra">
          <summary>{t("失败原因汇总", "Failure breakdown")}</summary>
          <div className="table-scroll">
            <table>
              <thead>
                <tr>
                  <th>{t("评测报告", "Report")}</th>
                  <th>{t("原因", "Reason")}</th>
                  <th>{t("次数", "Count")}</th>
                </tr>
              </thead>
              <tbody>
                {Object.entries(reports.failures).flatMap(([group, rows]) =>
                  rows.map(([reason, count]) => (
                    <tr key={`${group}/${reason}`}>
                      <td>{group}</td>
                      <td>{reason}</td>
                      <td>{number(count)}</td>
                    </tr>
                  )),
                )}
              </tbody>
            </table>
          </div>
        </details>
      )}
    </>
  );
}

function TerminalBenchDetails({ r, t }) {
  const costScope = r.cost_scope === "campaign" ? t("实验累计", "Campaign") : t("本批任务", "Cohort tasks");
  const outcomes = {
    resolved: ["通过", "Resolved"],
    unresolved: ["未通过", "Unresolved"],
    not_run: ["未运行", "Not run"],
    infra_error: ["执行环境异常", "Infrastructure error"],
    grading_error: ["判分异常", "Grading error"],
  };
  const short = (value) => (typeof value === "string" ? value.slice(0, 12) : "—");
  return (
    <section className="mt-4" aria-label={t("Terminal-Bench 判分详情", "Terminal-Bench grading details")}>
      <div className="metrics">
        <Stat value={`${r.resolved} / ${r.rate_denominator}`} label={t("通过 / 已判分", "Resolved / Graded")} />
        <Stat value={`${r.graded_count} / ${r.selected} · ${pct(r.coverage)}`} label={t("判分覆盖", "Grading coverage")} />
        <Stat value={number(r.not_run)} label={t("未运行", "Not run")} />
        <Stat value={number(r.infra_failed)} label={t("执行环境异常", "Infrastructure errors")} />
        <Stat value={number(r.grading_errors)} label={t("判分异常", "Grading errors")} />
      </div>
      <p className="muted small mt-3 mb-3">
        {t(
          "解决率仅以获得官方判分的题目为分母；未运行和未成功判分的题目单独列出。",
          "Resolved rate uses officially graded cases only; unstarted and ungraded cases are shown separately.",
        )}
      </p>
      <dl>
        <dt>{t("费用范围", "Cost scope")}</dt>
        <dd>{costScope}</dd>
        <dt>{t("已结算费用", "Settled cost")}</dt>
        <dd>{dollars(r.known_cost_usd)}</dd>
        <dt>{t("未结算预占", "Pending reservation")}</dt>
        <dd>
          {dollars(r.pending_reserved_usd)} · {t("非已计费用", "not a settled charge")}
        </dd>
        <dt>{t("实际总费用", "Actual total cost")}</dt>
        <dd>{r.cost_known === true ? dollars(r.actual_cost_usd) : t("待结算", "Unsettled")}</dd>
        {r.campaign_cost && (
          <>
            <dt>{t("实验累计已结算", "Campaign settled cost")}</dt>
            <dd>{dollars(r.campaign_cost.known_cost_usd)}</dd>
            <dt>{t("实验累计未结算预占", "Campaign pending reservation")}</dt>
            <dd>{dollars(r.campaign_cost.pending_reserved_usd)}</dd>
          </>
        )}
        <dt>{t("题集版本", "Dataset revision")}</dt>
        <dd>{r.dataset_version || "—"}</dd>
        <dt>{t("沿用已判分结果", "Carried graded results")}</dt>
        <dd>{number(r.carried_count)}</dd>
        <dt>{t("汇总来源", "Summary digest")}</dt>
        <dd className="mono" title={r.source_sha256}>
          {short(r.source_sha256)}
        </dd>
      </dl>
      <details className="mt-3">
        <summary className="text-xs font-medium text-primary cursor-pointer">
          {t("逐题判分与版本来源", "Per-case grading and source revisions")}
        </summary>
        <div className="table-scroll mt-2">
          <table>
            <thead>
              <tr>
                {[
                  t("题目", "Case"),
                  t("结果", "Outcome"),
                  t("官方评分", "Official reward"),
                  t("来源运行", "Source run"),
                  "Runtime",
                  t("沙箱 / 收集器", "Sandbox / collector"),
                ].map((label) => (
                  <th key={label}>{label}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {(r.cases || []).map((row) => (
                <tr key={row.instance_id}>
                  <td>{row.instance_id}</td>
                  <td>{t(...(outcomes[row.outcome] || [row.outcome, row.outcome]))}</td>
                  <td>{typeof row.reward === "number" ? number(row.reward) : "—"}</td>
                  <td>
                    {row.source_attempt?.run_id || "—"}
                    {row.source_attempt?.carried ? ` · ${t("沿用", "Carried")}` : ""}
                  </td>
                  <td className="mono" title={row.source_attempt?.runtime_commit}>
                    {short(row.source_attempt?.runtime_commit)}
                  </td>
                  <td
                    className="mono"
                    title={[row.source_attempt?.sandbox_commit, row.source_attempt?.collector_commit]
                      .filter(Boolean)
                      .join(" / ")}
                  >
                    {short(row.source_attempt?.sandbox_commit)} / {short(row.source_attempt?.collector_commit)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </section>
  );
}

function Run({ r, t, lang, audit, opened }) {
  const terminalSummary = r.source === "terminalbench_artifacts";
  const sweSummary = r.suite === "swebench" && r.source === "benchmark_artifacts";
  const runAudit = audit || (r.execution_valid === false ? r : null);
  const scores = sweSummary && r.graded_count === 0 ? {} : r.scores || {};
  const score = scoreForRun(scores, r.suite);
  return (
    <details className="run-item" data-run-id={r.run_id} open={opened || undefined}>
      <summary>
        <div className="run-identity">
          <strong>
            {r.suite} <SelectionInfo row={r} t={t} />
          </strong>
          <span>
            <RuntimeSubject row={r} t={t} />
            {r.variant
              ? ` · ${r.variant === "candidate" ? t("候选版", "Candidate") : t("基线版", "Baseline")}`
              : ""}
          </span>
        </div>
        <div className="run-meta">
          <Badge tone="neutral">{t(...EVALUATION_TYPES[evaluationType(r)])}</Badge>
          {runAudit ? <Badge tone="danger">{t("异常批次", "Affected run")}</Badge> : <Status r={r} t={t} />}
          <span className="mono">
            {r.source === "swe_progress" && Number.isInteger(r.graded_count)
              ? t(
                  `已提交 ${r.submitted} / ${r.selected} · 已收回非空补丁 ${r.patches} · 已归档判分 ${r.graded_count} / ${r.selected}，其中 ${r.resolved} 题通过`,
                  `Submitted ${r.submitted} / ${r.selected} · ${r.patches} nonempty patches · ${r.graded_count} / ${r.selected} officially graded, ${r.resolved} resolved`,
                )
              : r.source === "swe_progress"
                ? t(
                    `已提交 ${r.submitted} / ${r.selected} · 已收回非空补丁 ${r.patches} · 官方评分待归档`,
                    `Submitted ${r.submitted} / ${r.selected} · ${r.patches} nonempty patches collected · Awaiting official grading report`,
                  )
                : sweSummary && r.graded_count === 0
                  ? t("暂无官方判定", "No official verdicts")
                  : sweSummary
                    ? `${r.resolved} / ${r.selected} ${t("题已解决", "resolved")}`
                    : terminalSummary
                      ? `${r.graded_count} / ${r.selected} ${t("已判分", "graded")}`
                      : `${r.done} / ${r.planned} ${t("已处理", "processed")}`}
            {sweSummary &&
              Number.isInteger(r.graded_count) &&
              ` · ${t("判分覆盖", "Grading coverage")} ${r.graded_count} / ${r.selected}`}
          </span>
          <span className="run-date">{date(sweSummary ? r.created_at : r.updated_at, lang)}</span>
        </div>
        <div className="run-score">
          <strong>{score ? scoreValue(...score) : "—"}</strong>
          <small>
            {score
              ? terminalSummary && score[0] === "resolved_rate"
                ? t("已判分解决率", "Graded resolved rate")
                : metricName[score[0]]?.[lang === "zh" ? 0 : 1] || score[0]
              : t("暂无评分", "Unscored")}
          </small>
        </div>
        <span className="run-cost mono">
          {terminalSummary && r.cost_known !== true
            ? `${t("已知 ", "Known ")}${dollars(r.known_cost_usd)}`
            : dollars(r.cost_usd)}
        </span>
      </summary>
      <div className="run-detail">
        {runAudit && <p className="muted mb-3">{runAudit[`reason_${lang}`] || runAudit.invalid_reason}</p>}
        <dl>
          <EvaluationIdentity row={r} t={t} />
          <dt>{t("运行标识", "Run ID")}</dt>
          <dd className="mono">{r.run_id}</dd>
          {sweSummary && (
            <>
              <dt>{t("成绩来源", "Score source")}</dt>
              <dd>{t("官方评分器归档", "Official grader report")}</dd>
            </>
          )}
          {sweSummary && Number.isInteger(r.empty_patch_count) && (
            <>
              <dt>{t("有通过或未通过判定", "Graded resolved or unresolved")}</dt>
              <dd>
                {r.graded_count} / {r.selected}
              </dd>
              <dt>{t("空补丁", "Empty patches")}</dt>
              <dd>{r.empty_patch_count}</dd>
              <dt>{t("执行错误 / 判分异常", "Run errors / grading exceptions")}</dt>
              <dd>
                {r.errors} / {r.grading_errors}
              </dd>
            </>
          )}
          {r.provider_quota_interrupted_count > 0 && (
            <>
              <dt>{t("供应商额度中断且无补丁", "No patch after provider quota interruption")}</dt>
              <dd>{r.provider_quota_interrupted_count}</dd>
            </>
          )}
          <dt>{t("切分", "Split")}</dt>
          <dd>{r.split || "—"}</dd>
          <dt>{t("开始时间", "Started")}</dt>
          <dd>{date(r.started_at, lang)}</dd>
          {r.eval_set_version && (
            <>
              <dt>{t("题集版本", "Dataset version")}</dt>
              <dd>{r.eval_set_version}</dd>
            </>
          )}
          {r.protocol && (
            <>
              <dt>{t("评测范围", "Evaluation protocol")}</dt>
              <dd>{r.protocol}</dd>
            </>
          )}
          {r.variant && (
            <>
              <dt>{t("对照版本", "Comparison arm")}</dt>
              <dd>{r.variant}</dd>
            </>
          )}
          {r.eval_set_name && (
            <>
              <dt>{t("题集", "Dataset")}</dt>
              <dd>{r.eval_set_name}</dd>
            </>
          )}
          {r.labels_draft > 0 && (
            <>
              <dt>{t("标注状态", "Label status")}</dt>
              <dd>
                {t(
                  `${r.labels_draft} 道草稿回归题，尚未经人审`,
                  `${r.labels_draft} draft regression cases, not yet human-reviewed`,
                )}
              </dd>
            </>
          )}
        </dl>
        {terminalSummary ? (
          <TerminalBenchDetails r={r} t={t} lang={lang} />
        ) : (
          <div className="metrics">
            {Object.entries(scores).map(([k, v]) => (
              <Stat
                key={k}
                value={scoreValue(k, v)}
                label={metricName[k]?.[lang === "zh" ? 0 : 1] || k}
              />
            ))}
            {Object.entries(r.outcomes || {}).map(([k, v]) => (
              <Stat key={`outcome-${k}`} value={number(v)} label={k} />
            ))}
          </div>
        )}
      </div>
    </details>
  );
}

export function ResultsView(p) {
  const { t, lang, useFeed } = p;
  const capability = useFeed("/api/capability.json");
  const pendingFragment = useRef(location.hash);
  const cancelScroll = useRef(() => {});
  const searchHistory = useRef(false);
  const [fragmentNavigation, setFragmentNavigation] = useState(0);
  const [{ view, search }, setRecordLocation] = useState(() =>
    readResultLocation(location.href),
  );
  const [status, setStatus] = useState("");
  const [split, setSplit] = useState("");
  const [type, setType] = useState(() => {
    const initial = new URLSearchParams(location.search).get("type");
    return Object.hasOwn(EVALUATION_TYPES, initial) ? initial : "";
  });

  const live = p.live
    ? {
        ...p.live,
        runs: (p.live.runs || []).filter((row) => matchesEvaluationType(row, type)),
      }
    : p.live;
  const archive = filterEvaluationArchive(p.archive, type);
  const benchmarks = p.benchmarks
    ? {
        ...p.benchmarks,
        campaigns: !type || type === "runtime" ? p.benchmarks.campaigns : [],
        runs: (p.benchmarks.runs || []).filter((row) => matchesEvaluationType(row, type)),
        exclusions: (p.benchmarks.exclusions || []).filter((row) =>
          matchesEvaluationType(row, type),
        ),
      }
    : p.benchmarks;
  const filteredProps = { ...p, live, archive, benchmarks };

  useLayoutEffect(() => {
    const navigate = () => {
      cancelScroll.current();
      searchHistory.current = false;
      setRecordLocation(readResultLocation(location.href));
      const nextType = new URLSearchParams(location.search).get("type");
      setType(Object.hasOwn(EVALUATION_TYPES, nextType) ? nextType : "");
      setStatus("");
      setSplit("");
      pendingFragment.current = location.hash;
      setFragmentNavigation((value) => value + 1);
    };
    const cancelPending = () => {
      pendingFragment.current = null;
      cancelScroll.current();
    };
    const cancelForKey = (event) => {
      if (event.target.closest?.("input,textarea,select,[contenteditable=true]")) return;
      if (["ArrowUp", "ArrowDown", "PageUp", "PageDown", "Home", "End", " "].includes(event.key))
        cancelPending();
    };
    window.addEventListener("popstate", navigate);
    window.addEventListener("hashchange", navigate);
    window.addEventListener("wheel", cancelPending, { passive: true });
    window.addEventListener("touchstart", cancelPending, { passive: true });
    window.addEventListener("pointerdown", cancelPending, { passive: true });
    window.addEventListener("keydown", cancelForKey);
    return () => {
      window.removeEventListener("popstate", navigate);
      window.removeEventListener("hashchange", navigate);
      window.removeEventListener("wheel", cancelPending);
      window.removeEventListener("touchstart", cancelPending);
      window.removeEventListener("pointerdown", cancelPending);
      window.removeEventListener("keydown", cancelForKey);
      cancelScroll.current();
    };
  }, []);

  const fragmentReady = Boolean(
    p.site &&
      p.live &&
      p.archive &&
      p.benchmarks &&
      ((type && type !== "model") || capability.loaded),
  );
  useEffect(() => {
    const hash = pendingFragment.current;
    if (!resultFragmentTarget(hash) || !fragmentReady) return;
    cancelScroll.current = afterResultLayout(hash, () => {
      if (pendingFragment.current === hash) pendingFragment.current = null;
    });
    return () => cancelScroll.current();
  }, [fragmentNavigation, fragmentReady, type, view]);

  function changeType(value) {
    setType(value);
    const url = new URL(location.href);
    if (value) url.searchParams.set("type", value);
    else url.searchParams.delete("type");
    window.history.replaceState(null, "", url);
  }
  function changeView(nextView) {
    searchHistory.current = false;
    const next = { view: nextView, search };
    const url = resultLocation(location.href, next);
    if (url.href !== location.href) window.history.pushState(null, "", url);
    setRecordLocation(next);
    cancelScroll.current();
    pendingFragment.current = url.hash;
    setFragmentNavigation((value) => value + 1);
  }
  function changeSearch(nextSearch) {
    cancelScroll.current();
    pendingFragment.current = null;
    const next = { view, search: nextSearch };
    const url = resultLocation(location.href, next);
    if (url.href !== location.href) {
      window.history[searchHistory.current ? "replaceState" : "pushState"](null, "", url);
      searchHistory.current = true;
    }
    setRecordLocation(next);
  }

  const rows = reportRuns(live, archive, benchmarks);
  const campaigns = !type || type === "runtime" ? benchmarks?.campaigns || [] : [];
  const standalone = separateCampaignRuns(live, archive, benchmarks);
  const memberIds = campaignMemberIds(campaigns);
  const standaloneRows = rows.filter(
    (r) => r.suite !== "swebench" || !memberIds.has(r.run_id),
  );
  const memberRows = new Map(
    rows.filter((r) => r.suite === "swebench").map((r) => [r.run_id, r]),
  );
  const matchingCampaigns = campaigns.filter((c) =>
    campaignMatches(c, memberRows, {
      search,
      status: view === "recent" ? status : "",
      split,
    }),
  );
  const campaignCards = matchingCampaigns.map((c) => (
    <SweCampaign
      key={c.campaign_id}
      campaign={c}
      rows={memberRows}
      search={search}
      t={t}
      renderRun={(r, opened) => <Run key={r.run_id} r={r} {...p} opened={opened} />}
    />
  ));
  const filtered = standaloneRows.filter(
    (r) =>
      (!status || (status === "invalid" ? r.valid === false : r.status === status)) &&
      (!split || r.split === split) &&
      matchesRunSearch(r, search),
  );
  const reports = standalone.archive?.reports || {};
  const archiveBenchmarks = (reports.benchmarks || [])
    .map((row) => {
      const official = memberRows.get(row.run_id);
      return {
        suite: "swebench",
        ...row,
        ...(official?.source === "benchmark_artifacts" ? official : {}),
      };
    })
    .filter(
      (row) => matchesRunSearch(row, search) && (!split || !row.split || row.split === split),
    );
  const history = sortRuns(reports.runs || []).filter(
    (r) => (!split || r.split === split) && matchesRunSearch({ suite: "task-loop", ...r }, search),
  );
  const running = rows.filter((r) => r.status === "running");
  const standaloneRunning = standaloneRows.filter((r) => r.status === "running");
  const hasLiveMetrics = Boolean(live && !live.unavailable && live.source !== "none");
  const recentCostSum = rows.reduce(
    (s, r) => s + (r.cost_known === false ? r.known_cost_usd || 0 : r.cost_usd || 0),
    0,
  );
  const recentCostLabel = hasLiveMetrics
    ? `${rows.some((r) => r.cost_known === false) ? t("已知 ", "Known ") : ""}${dollars(recentCostSum)}`
    : "—";

  const splitOptions = [
    { value: "", label: t("全部切分", "All splits") },
    ...Array.from(
      new Set([...rows, ...(reports.runs || [])].map((r) => r.split).filter(Boolean)),
    ).map((k) => ({ value: k, label: k })),
  ];

  const statusOptions = [
    { value: "", label: t("全部状态", "All statuses") },
    { value: "finished", label: t("已完成", "Completed") },
    { value: "partial", label: t("部分判分", "Partially graded") },
    { value: "paused", label: t("额度中断", "Quota interruption") },
    { value: "awaiting_grade", label: t("待判分归档", "Awaiting grading report") },
    { value: "running", label: t("运行中", "Running") },
    { value: "stalled", label: t("长时间未更新", "Stalled") },
    { value: "invalid", label: t("无效", "Invalid") },
  ];

  return (
    <>
      <div className="track-bar">
        <SegmentedControl
          kind="tabs"
          variant="tray"
          size="md"
          aria-label={t("评测专题切换", "Evaluation tracks")}
          value={type}
          onChange={changeType}
          options={[
            { value: "", label: t("全部专题", "All tracks") },
            { value: "runtime", label: t("代码与运行时基准", "Runtime & Coding") },
            { value: "ablation", label: t("工程性能与消融对照", "Engineering & Ablations") },
            { value: "model", label: t("模型能力矩阵", "Model Capability Matrix") },
          ]}
        />
      </div>

      <ResultAnalytics
        {...filteredProps}
        capability={capability.data}
        benchmarks={benchmarks}
        showCapability={!type || type === "model"}
        capabilityError={capability.error}
      />

      <ExperimentsView
        {...filteredProps}
        type={type}
        date={date}
        number={number}
        pct={pct}
        dollars={dollars}
        EvaluationIdentity={EvaluationIdentity}
        includePublished={!type || type === "ablation"}
      />

      <div className="kpi-grid result-stats">
        <StatCard
          icon={<CheckCircle2 className="size-4" aria-hidden="true" />}
          label={t("最近完成", "Recently completed")}
          value={hasLiveMetrics ? rows.filter((r) => r.status === "finished").length : "—"}
        />
        <StatCard
          icon={<Activity className="size-4" aria-hidden="true" />}
          label={t("正在运行", "Running")}
          value={hasLiveMetrics ? running.length : "—"}
        />
        <StatCard
          icon={<AlertTriangle className="size-4" aria-hidden="true" />}
          label={t("长时间未更新", "Stalled")}
          value={hasLiveMetrics ? rows.filter((r) => r.status === "stalled").length : "—"}
        />
        <StatCard
          icon={<Coins className="size-4" aria-hidden="true" />}
          label={t("最近运行费用", "Recent run cost")}
          value={recentCostLabel}
        />
      </div>

      {standaloneRunning.length > 0 && (
        <Card className="active-runs-card">
          <CardHeader
            titleAs="h2"
            title={
              <span className="inline-flex items-center gap-2">
                <span>{t("运行中", "Running now")}</span>
                <Badge tone="info" live>{standaloneRunning.length}</Badge>
              </span>
            }
            action={
              <ThinkingLoader
                size="sm"
                variant="plain"
                phases={[t("实时遥测同步中", "Syncing live telemetry")]}
              />
            }
          />
          <CardContent>
            {standaloneRunning.map((r) => {
              const ratio = r.planned ? Math.min(100, Math.round((r.done / r.planned) * 100)) : 0;
              return (
                <div className="live-progress" key={r.run_id}>
                  <div className="live-progress-head">
                    <strong>
                      {r.suite} <SelectionInfo row={r} t={t} />
                    </strong>
                    <span className="mono text-xs text-muted-foreground">
                      {r.done} / {r.planned} ({ratio}%)
                    </span>
                  </div>
                  <div className="live-progress-track" aria-hidden="true">
                    <div className="live-progress-fill" style={{ width: `${Math.max(4, ratio)}%` }} />
                  </div>
                  <small>
                    <RuntimeSubject row={r} t={t} fallback={r.subject} /> · {dollars(r.cost_usd)}
                  </small>
                </div>
              );
            })}
          </CardContent>
        </Card>
      )}

      <div className="results-switch" id="run-records">
        <SegmentedControl
          variant="tray"
          size="md"
          aria-label={t("结果范围", "Result scope")}
          value={view}
          onChange={changeView}
          options={[
            {
              value: "recent",
              label: t("最近记录", "Recent records"),
              count: standaloneRows.length + campaigns.length,
            },
            {
              value: "archive",
              label: t("全部报告", "All reports"),
              count: (reports.runs || []).length + campaigns.length,
            },
          ]}
        />
      </div>

      <div className="filterbar">
        <div className="flex-1 min-w-[220px]">
          <TextField
            data-run-records-search
            clearable
            size="md"
            prefix={<Search className="size-3.5" aria-hidden="true" />}
            aria-describedby="record-search-scope"
            aria-label={t("搜索评测、模型", "Search evaluations and models")}
            placeholder={t("搜索评测、模型…", "Search evaluations, models…")}
            value={search}
            onChange={(e) => changeSearch(e.target.value)}
            onClear={() => changeSearch("")}
            onBlur={() => {
              searchHistory.current = false;
            }}
          />
        </div>
        <Select
          size="md"
          className="min-w-[155px]"
          aria-label={t("数据切分", "Split")}
          value={split}
          onChange={setSplit}
          options={splitOptions}
        />
        {view === "recent" && (
          <Select
            size="md"
            className="min-w-[165px]"
            aria-label={t("运行状态", "Run status")}
            value={status}
            onChange={setStatus}
            options={statusOptions}
          />
        )}
      </div>

      <p className="muted text-xs" id="record-search-scope" data-record-search-scope>
        {t(
          "搜索词仅筛选下方运行记录，不影响上方图表和能力矩阵。",
          "Search filters only the run records below, not the charts or capability matrix above.",
        )}
      </p>

      <div className="section-caption">
        <span>
          {view === "recent"
            ? t(
                `${filtered.length + matchingCampaigns.length} 条记录 · 自动汇集进度与报告`,
                `${filtered.length + matchingCampaigns.length} records · Live progress and reports`,
              )
            : t(
                `${history.length + matchingCampaigns.length} 份报告 · 每 10 秒自动更新`,
                `${history.length + matchingCampaigns.length} reports · Refreshes every 10 seconds`,
              )}
        </span>
        <span>
          {view === "recent" && rows[0]?.updated_at
            ? `${t("最近结果", "Latest result")} ${date(rows[0].updated_at, lang)}`
            : archive?.task_loop_source?.checked_at
              ? `${t("报告检查", "Reports checked")} ${date(archive.task_loop_source.checked_at, lang)}`
              : archive?.generated_at
                ? `${t("归档更新", "Archive updated")} ${archive.generated_at}`
                : ""}
        </span>
      </div>

      {view === "archive" && archive?.status === "unavailable" && (
        <div role="status" className="notice">
          {archive.error === "archive_missing"
            ? t("暂无历史报告", "No archived reports yet")
            : t("历史报告暂不可用", "The report archive is temporarily unavailable")}
        </div>
      )}
      {view === "archive" && archive?.stale && (
        <div role="status" className="notice">
          {t("显示上次获取的报告", "Showing the last available reports")}
        </div>
      )}

      {view === "recent" ? (
        !live ? (
          <Loading label={t("正在加载运行记录", "Loading recent runs")}>
            <div className="flex flex-col gap-3 py-4">
              <Skeleton width="100%" height={76} />
              <Skeleton width="100%" height={76} />
              <Skeleton width="100%" height={76} />
            </div>
          </Loading>
        ) : filtered.length || campaignCards.length ? (
          <div className="run-list">
            {campaignCards}
            {filtered.map((r) => (
              <Run
                key={r.run_id}
                r={r}
                {...p}
                audit={benchmarks?.exclusions?.find(
                  (a) => a.suite === r.suite && a.run_id === r.run_id,
                )}
              />
            ))}
          </div>
        ) : (
          <EmptyState
            title={t("没有符合条件的运行", "No matching runs")}
            text={t("请尝试更换筛选状态或清空搜索关键词。", "Try adjusting status filters or clearing your search query.")}
          />
        )
      ) : !archive ? (
        <Loading label={t("正在加载归档报告", "Loading archived reports")}>
          <div className="flex flex-col gap-3 py-4">
            <Skeleton width="100%" height={220} />
          </div>
        </Loading>
      ) : (
        <>
          {campaignCards}
          <div className="table-scroll">
            <table id="runs">
              <thead>
                <tr>
                  {[
                    t("评测报告", "Report"),
                    t("切分", "Split"),
                    t("任务成功率", "Task success"),
                    t("分诊", "Triage"),
                    t("规划", "Plan"),
                    t("判定", "Verdict"),
                    t("费用", "Cost"),
                  ].map((x) => (
                    <th key={x}>{x}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {history.map((r, i) => (
                  <tr key={i}>
                    <td>
                      <details>
                        <summary>
                          <RuntimeSubject
                            row={{ suite: "task-loop", ...r }}
                            t={t}
                            fallback={r[`label_${lang}`] || r.group}
                          />{" "}
                          · {r[`label_${lang}`] || r.group}
                          {r.variant
                            ? ` · ${r.variant === "candidate" ? t("候选版", "Candidate") : t("基线版", "Baseline")}`
                            : ""}
                        </summary>
                        <dl className="mt-2">
                          <EvaluationIdentity row={{ suite: "task-loop", ...r }} t={t} />
                          <dt>{t("任务通过", "Tasks passed")}</dt>
                          <dd>
                            {r.task_pass} / {r.task_total}
                          </dd>
                          <dt>{t("回退次数", "Fallbacks")}</dt>
                          <dd>{r.fallbacks}</dd>
                          <dt>{t("结构错误", "Structure errors")}</dt>
                          <dd>{r.structured_failures}</dd>
                          <dt>{t("轮次判定", "Round verdicts")}</dt>
                          <dd>{pct(r.rounds)}</dd>
                          <dt>{t("Reviewer 样本", "Reviewer samples")}</dt>
                          <dd>{r.reviewer_samples ?? "—"}</dd>
                          {r.run_id && (
                            <>
                              <dt>{t("运行标识", "Run ID")}</dt>
                              <dd className="mono">{r.run_id}</dd>
                            </>
                          )}
                          {r.labels_draft > 0 && (
                            <>
                              <dt>{t("标注状态", "Label status")}</dt>
                              <dd>
                                {t(
                                  `${r.labels_draft} 道草稿回归题`,
                                  `${r.labels_draft} draft regression cases`,
                                )}
                              </dd>
                            </>
                          )}
                        </dl>
                      </details>
                      <small>
                        {date(r.created_at, lang)}
                        {r.valid === false ? ` · ${t("无效", "Invalid")}` : ""}
                      </small>
                    </td>
                    <td>
                      {r.split} <SelectionInfo row={r} t={t} />
                    </td>
                    <td>
                      {r.task_total > 0 && Number.isFinite(r.task_pass)
                        ? pct(r.task_pass / r.task_total)
                        : "—"}
                    </td>
                    <td>{pct(r.triage)}</td>
                    <td>{pct(r.shape)}</td>
                    <td>{pct(r.reviewer)}</td>
                    <td>{dollars(r.total_usd)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {!history.length && !campaignCards.length && (
            <EmptyState
              className="mt-4"
              title={t("没有符合条件的归档报告", "No matching archived reports")}
            />
          )}

          {archiveBenchmarks.length > 0 && (
            <>
              <div className="section-heading">
                <h2>{t("代码任务归档", "Coding benchmarks")}</h2>
              </div>
              <div className="archive-grid">
                {archiveBenchmarks.map((r, i) => (
                  <Card key={r.run_id || i}>
                    <CardHeader
                      titleAs="h3"
                      title={
                        <span>
                          <RuntimeSubject row={r} t={t} /> <SelectionInfo row={r} t={t} />
                        </span>
                      }
                    />
                    <CardContent>
                      <b className="large-score">{r.graded_count === 0 ? "—" : pct(r.rate)}</b>
                      <p className="text-xs text-muted-foreground">
                        {r.graded_count === 0
                          ? t("暂无官方判定", "No official verdicts")
                          : `${r.resolved} / ${r.selected} ${t("题已解决", "resolved")}`}
                        {Number.isInteger(r.graded_count) &&
                          ` · ${t("官方判分覆盖", "Official grading coverage")} ${r.graded_count}/${r.selected}`}
                        {" · "}
                        {dollars(r.cost_usd)}
                      </p>
                      <small className="mono block mt-1">{r.run_id}</small>
                      <details className="benchmark-detail">
                        <summary>{t("查看判分详情", "Grading details")}</summary>
                        <dl className="mt-2">
                          <EvaluationIdentity row={r} t={t} />
                          <dt>{t("完整度", "Completeness")}</dt>
                          <dd>{r.complete ? t("全部完成", "Complete") : t("部分完成", "Partial")}</dd>
                          <dt>{t("环境", "Environment")}</dt>
                          <dd>{r.environment || "—"}</dd>
                          <dt>{t("轮次中位数", "Median rounds")}</dt>
                          <dd>{number(r.rounds_median)}</dd>
                          <dt>{t("单题费用", "Cost / case")}</dt>
                          <dd>{dollars(r.per_problem_usd)}</dd>
                        </dl>
                        {[
                          ["by_repo", t("按仓库", "By repository")],
                          ["by_difficulty", t("按难度", "By difficulty")],
                          ["gradings", t("判分状态", "Grading status")],
                        ].map(([key, label]) => (
                          <section key={key}>
                            <h4>{label}</h4>
                            <dl>
                              {Object.entries(r[key] || {}).map(([name, value]) => (
                                <React.Fragment key={name}>
                                  <dt>{name}</dt>
                                  <dd>
                                    {typeof value === "object"
                                      ? Object.entries(value)
                                          .map(([k, v]) => `${k}: ${number(v)}`)
                                          .join(" · ")
                                      : number(value)}
                                  </dd>
                                </React.Fragment>
                              ))}
                            </dl>
                          </section>
                        ))}
                      </details>
                    </CardContent>
                  </Card>
                ))}
              </div>
            </>
          )}

          <ArchiveExtras reports={reports} {...p} />

          {(reports.contexts || []).length > 0 && (
            <>
              <div className="section-heading">
                <h2>{t("上下文评测", "Context evaluations")}</h2>
              </div>
              <div className="table-scroll">
                <table>
                  <thead>
                    <tr>
                      <th>{t("报告", "Report")}</th>
                      <th>{t("切分", "Split")}</th>
                      <th>{t("完整上下文", "Full context")}</th>
                      <th>{t("仅遮罩", "Mask only")}</th>
                      <th>{t("保留率", "Retention")}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {reports.contexts.map((r, i) => (
                      <tr key={i}>
                        <td>
                          <details>
                            <summary>
                              <RuntimeSubject row={{ suite: "context", ...r }} t={t} /> · {r.group}
                            </summary>
                            <dl className="mt-2">
                              <EvaluationIdentity row={{ suite: "context", ...r }} t={t} />
                              <dt>{t("日期", "Date")}</dt>
                              <dd>{r.date || "—"}</dd>
                              <dt>{t("验收", "Gate")}</dt>
                              <dd>
                                {r.gate == null
                                  ? "—"
                                  : r.gate
                                    ? t("通过", "Passed")
                                    : t("未通过", "Failed")}
                              </dd>
                              <dt>{t("重复率", "Repeat rate")}</dt>
                              <dd>{pct(r.repeat_rate)}</dd>
                            </dl>
                          </details>
                        </td>
                        <td>
                          {r.split} <SelectionInfo row={r} t={t} />
                        </td>
                        <td>{pct(r.full_probe)}</td>
                        <td>{pct(r.mask_probe)}</td>
                        <td>{pct(r.full_retention)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          )}
        </>
      )}

      <p className="method-note">
        {t(
          "不同任务的指标口径不同，分数不跨任务直接比较。评测模型通过第三方服务调用，运行费用按报告记录。",
          "Metrics differ across tasks and should not be compared directly. Evaluation models are accessed through third-party services; costs are reported per run.",
        )}
      </p>
    </>
  );
}
