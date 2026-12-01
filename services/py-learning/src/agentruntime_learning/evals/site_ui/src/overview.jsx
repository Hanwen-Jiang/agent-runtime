import React from "react";
import {
  ArrowUpRight,
  Cpu,
  DatabaseZap,
  Layers,
  Terminal,
} from "lucide-react";
import { Badge } from "@/components/ui/badge-clean";
import { Card, CardContent, CardFooter, CardHeader } from "@/components/ui/card-clean";
import { ChangeSummary } from "@/components/ui/change-summary-clean";
import { CompactBreakdown } from "@/components/ui/compact-breakdown-clean";
import { Loading, Skeleton } from "@/components/ui/skeleton-clean";
import { BentoCard, BentoGrid } from "@/components/21st/bento-grid";
import { StatsChartTabs } from "@/components/21st/stats-chart-tabs";

const HEADLINE_CARDS = [
  {
    id: "swe",
    tag_zh: "代码生成与修复",
    tag_en: "Coding & Repair",
    title_zh: "SWE-bench Verified（抽样 50 题）",
    title_en: "SWE-bench Verified (50-case sample)",
    before: "60.0%",
    after: "86.0%",
    delta_zh: "+26.0 pp · 30 → 43 题",
    delta_en: "+26.0 pp · 30 → 43 resolved",
    beforePct: 60,
    afterPct: 86,
    tone: "success",
    Icon: Terminal,
    summary_zh:
      "官方 Docker 隐藏测试判分，面向代码任务的 Planner → Stage（DAG）→ Reviewer 执行闭环持续调优。",
    summary_en:
      "Official Docker hidden-test grading across a Planner → Stage (DAG) → Reviewer execution loop.",
    href: "/results?type=runtime&trend=swebench&metric=resolved_rate&batch=init-50#trend-swebench",
    cta_zh: "查看趋势图",
    cta_en: "View trend",
  },
  {
    id: "rag",
    tag_zh: "知识库与记忆检索",
    tag_en: "RAG & Code Retrieval",
    title_zh: "LongMemEval & 代码定义定位",
    title_en: "LongMemEval & Code Definition RAG",
    before: "18.2%",
    after: "75.8%",
    delta_zh: "代码首引 6/33 → 25/33 · Recall@5 96%",
    delta_en: "Code Hit@1 6/33 → 25/33 · Recall@5 96%",
    beforePct: 18.2,
    afterPct: 75.8,
    tone: "info",
    Icon: DatabaseZap,
    summary_zh:
      "Tree-sitter 结构切分 + Milvus／BM25 混合召回 + RRF 重排与显式符号召回，支持源码哈希核验。",
    summary_en:
      "Tree-sitter structural chunking, Milvus + BM25 hybrid retrieval, RRF reranking and symbol lookup.",
    href: "/results?type=ablation#experiment-engineering-20261123-rag-lookup",
    cta_zh: "查看检索对照",
    cta_en: "View RAG charts",
  },
  {
    id: "context",
    tag_zh: "长上下文工程",
    tag_en: "Context Engineering",
    title_zh: "LongBench v2（40 题对照）",
    title_en: "LongBench v2 (40-question cohort)",
    before: "47.5%",
    after: "75.0%",
    delta_zh: "+27.5 pp · 事实保留率显著提升",
    delta_en: "+27.5 pp · higher fact retention",
    beforePct: 47.5,
    afterPct: 75,
    tone: "purple",
    Icon: Layers,
    summary_zh:
      "稳定提示词前缀缓存、大输出按余量转存与关键事实回填，兼顾长任务上下文成本与记忆保真度。",
    summary_en:
      "Prefix caching, output offloading, and key-fact verification for long-horizon agent tasks.",
    href: "/results?type=ablation&trend=longbench-context&metric=confirmed_share&batch=longbench-40#trend-longbench-context",
    cta_zh: "查看上下文对照",
    cta_en: "View context chart",
  },
  {
    id: "infra",
    tag_zh: "云原生沙箱与高并发",
    tag_en: "Sandbox & High Concurrency",
    title_zh: "Firecracker 预热池 & 200 并发压测",
    title_en: "Firecracker Warm Pool & 200-Conc. API",
    before: "1.23 s",
    after: "0.052 s",
    delta_zh: "P95 降 95.7% · 吞吐 3.09× (190.2k req/s)",
    delta_en: "P95 -95.7% · 3.09× QPS (190.2k req/s)",
    beforePct: 100,
    afterPct: 4.3,
    lowerIsBetter: true,
    tone: "success",
    Icon: Cpu,
    summary_zh:
      "Rust 沙箱预热池消除冷启动等待；Go 网关层以 RWMutex + singleflight + 终态缓存实现 3.09× 吞吐提升。",
    summary_en:
      "Rust microVM warm pool cuts cold boot wait; Go RWMutex + singleflight + terminal cache lifts QPS 3.09x.",
    href: "/results?type=ablation#experiment-engineering-20261107-sandbox-warmpool",
    cta_zh: "查看性能图表",
    cta_en: "View perf charts",
  },
];

const QUICK_NAV = [
  {
    href: "/results?type=runtime",
    badge_zh: "端到端基准",
    badge_en: "End-to-End",
    title_zh: "代码与运行时基准",
    title_en: "Runtime & Coding Benchmarks",
    desc_zh: "SWE-bench Verified 与 Terminal-Bench 2.0 端到端官方判分与历史演进。",
    desc_en: "End-to-end official grading on SWE-bench Verified and Terminal-Bench 2.0.",
  },
  {
    href: "/results?type=ablation",
    badge_zh: "控制变量",
    badge_en: "Controlled",
    title_zh: "工程性能与消融对照",
    title_en: "Engineering & Ablation Studies",
    desc_zh: "沙箱启动速度、200 并发高吞吐压测、代码与记忆 RAG、长上下文策略控制变量实验。",
    desc_en: "Controlled comparisons for sandbox latency, 200-concurrency throughput, RAG, and context management.",
  },
  {
    href: "/results?type=model#capability-matrix",
    badge_zh: "五角色矩阵",
    badge_en: "5-Role Matrix",
    title_zh: "多角色模型能力矩阵",
    title_en: "Multi-Role Capability Matrix",
    desc_zh: "覆盖规划、分诊、工具调用（BFCL v4）、评审（JudgeBench）与压缩 5 类角色，支持最新与 21 模型历史视图切换。",
    desc_en: "Model selection matrix across planning, routing, tool use (BFCL v4), judging and compaction.",
  },
];

function ComparisonVisual({ card, t }) {
  return (
    <div className="w-full rounded-xl border border-border bg-muted/50 p-3.5">
      <div className="flex items-baseline justify-between gap-2 mb-3">
        <div className="flex items-baseline gap-2 font-mono">
          <span className="text-xs text-muted-foreground">{card.before}</span>
          <span className="text-xs text-muted-foreground" aria-hidden="true">→</span>
          <strong className="text-xl font-semibold tracking-tight text-foreground">{card.after}</strong>
        </div>
        <Badge tone={card.tone} size="sm">
          {card.lowerIsBetter ? t("延迟骤降", "Latency cut") : t("实测提升", "Verified lift")}
        </Badge>
      </div>
      <div className="flex flex-col gap-2">
        <div className="grid grid-cols-[40px_1fr] items-center gap-2 text-[11px] text-muted-foreground">
          <span>{t("基线", "Base")}</span>
          <div className="h-1.5 w-full rounded-full bg-background overflow-hidden border border-border">
            <div
              className="h-full rounded-full bg-muted-foreground/45"
              style={{ width: `${Math.max(5, Math.min(100, card.beforePct))}%` }}
            />
          </div>
        </div>
        <div className="grid grid-cols-[40px_1fr] items-center gap-2 text-[11px] text-foreground font-medium">
          <span>{t("优化", "Opt.")}</span>
          <div className="h-1.5 w-full rounded-full bg-background overflow-hidden border border-border">
            <div
              className="h-full rounded-full"
              style={{
                width: `${Math.max(5, Math.min(100, card.afterPct))}%`,
                background: card.lowerIsBetter ? "var(--success)" : "var(--accent)",
              }}
            />
          </div>
        </div>
      </div>
    </div>
  );
}

export function OverviewShowcase({ t, lang, site, total, number, tr, Frameworks, props }) {
  const cats = {};
  for (const d of site?.datasets || []) {
    cats[d.eval_category] = (cats[d.eval_category] || 0) + d.counts.total;
  }

  const periods = [
    {
      id: "swe",
      label: "SWE-bench",
      value: 86.0,
      delta: 26.0,
      labels: [t("基线", "Baseline"), t("Schema 修复", "Schema repair"), t("循环守卫", "Test guard"), t("轮次调优", "Loop tuning"), t("当前", "Current")],
      points: [60.0, 68.0, 74.0, 80.0, 86.0],
      hint: t("50 题抽样集官方 Docker 隐藏测试解决率：30/50 → 43/50 (+26.0 pp)", "Official Docker hidden-test resolve rate on 50-case cohort: 30/50 → 43/50 (+26.0 pp)"),
      footer: [
        { label: t("基线", "Baseline"), value: "60.0%" },
        { label: t("当前", "Current"), value: "86.0%" },
        { label: t("净增题数", "Gain"), value: "+13" },
      ],
    },
    {
      id: "rag",
      label: t("代码检索", "Code RAG"),
      value: 75.8,
      delta: 57.6,
      labels: ["BM25", "Dense", t("混合召回", "Hybrid"), "AST + RRF"],
      points: [18.2, 42.4, 60.6, 75.8],
      hint: t("代码定义首引命中率 Hit@1：6/33 → 25/33；长记忆 Recall@5 达 96%", "Code definition Hit@1: 6/33 → 25/33; LongMemEval Recall@5 reached 96%"),
      footer: [
        { label: "BM25 Hit@1", value: "18.2%" },
        { label: "AST + RRF", value: "75.8%" },
        { label: "Memory R@5", value: "96.0%" },
      ],
    },
    {
      id: "context",
      label: "LongBench v2",
      value: 75.0,
      delta: 27.5,
      labels: [t("截断基线", "Truncate"), t("外置转存", "Offload"), t("前缀缓存", "Prefix cache"), t("探针回填", "Fact probe")],
      points: [47.5, 57.5, 67.5, 75.0],
      hint: t("40 题长上下文对照：稳定前缀缓存 + 事实保留校验，准确率 +27.5 pp", "40-case LongBench v2 cohort: prefix cache + fact verification (+27.5 pp)"),
      footer: [
        { label: t("基线", "Baseline"), value: "47.5%" },
        { label: t("当前", "Current"), value: "75.0%" },
        { label: t("样本数", "Cohort"), value: "40" },
      ],
    },
    {
      id: "sandbox",
      label: t("沙箱加速", "Warm Pool"),
      value: 95.7,
      delta: 95.7,
      labels: [t("冷启动", "Cold boot"), t("镜像预拉", "Pre-pull"), t("预热池", "Warm pool"), t("预热+缓存", "Pool+Cache")],
      points: [0, 52.4, 83.1, 95.7],
      hint: t("Firecracker microVM 预热池使 P95 启动延迟由 1.23 s 降至 0.052 s (-95.7%)", "Firecracker warm pool reduced P95 boot latency from 1.23 s to 0.052 s (-95.7%)"),
      footer: [
        { label: t("冷启动 P95", "Cold P95"), value: "1.23 s" },
        { label: t("预热后 P95", "Warm P95"), value: "0.052 s" },
        { label: "200-Conc. QPS", value: "190.2k/s" },
      ],
    },
  ];

  const changes = [
    {
      label: "SWE-bench Verified",
      change: t("提升至 86.0%（43/50 题，较基线 +26.0 pp）", "Up to 86.0% (43/50 resolved, +26.0 pp vs baseline)"),
      tone: "good",
      direction: "up",
    },
    {
      label: t("代码定义检索", "Code RAG Hit@1"),
      change: t("由 18.2% 跃升至 75.8%（25/33 首引命中）", "Jumped from 18.2% to 75.8% (25/33 top-1 hits)"),
      tone: "good",
      direction: "up",
    },
    {
      label: "LongBench v2",
      change: t("40 题对照达 75.0%（+27.5 pp 保留率提升）", "Reached 75.0% on 40-question cohort (+27.5 pp)"),
      tone: "good",
      direction: "up",
    },
    {
      label: t("Firecracker 延迟", "Sandbox P95"),
      change: t("由 1.23 s 降至 0.052 s（-95.7%，200 并发 190.2k req/s）", "Dropped from 1.23 s to 0.052 s (-95.7%, 190.2k QPS)"),
      tone: "good",
      direction: "down",
    },
  ];

  const breakdownItems = [
    { id: "original", label: t("官方原题", "Official"), value: total.original || 0, color: "var(--chart-1)" },
    { id: "adapted", label: t("适配扩展", "Adapted"), value: total.adapted || 0, color: "var(--chart-2)" },
    { id: "authored", label: t("自研题库", "In-house"), value: total.authored || 0, color: "var(--chart-3)" },
  ].filter((item) => item.value > 0);

  return (
    <div className="overview-stack">
      <section aria-label={t("核心演进趋势", "Flagship progression")}>
        <StatsChartTabs
          className="max-w-none"
          title={t("Agent Runtime 核心实测演进", "Agent Runtime Verified Progression")}
          description={t(
            "切换维度查看端到端修复、结构化检索、长上下文保真与云原生沙箱加速轨迹",
            "Switch tracks to inspect end-to-end coding repair, structural RAG, context retention, and sandbox latency cuts",
          )}
          periods={periods}
          defaultPeriod="swe"
          suffix="%"
          decimals={1}
          locale={lang === "zh" ? "zh-CN" : "en-US"}
          currentLabel={t("实测阶段", "Verified stage")}
          chart="line"
          chartHeight={210}
          variant="card"
          showChartSwitcher
          showComparison={false}
          showInsight
        />
      </section>

      <section aria-label={t("核心评测成果", "Headline evaluation results")}>
        <div className="section-heading">
          <h2>{t("核心实测突破", "Verified engineering breakthroughs")}</h2>
          <a href="/results" className="inline-flex items-center gap-1">
            {t("进入完整评测看板", "Open full dashboard")}
            <ArrowUpRight className="size-3.5" aria-hidden="true" />
          </a>
        </div>
        <BentoGrid columns={2} animateOnView={false}>
          {HEADLINE_CARDS.map((card) => {
            const Icon = card.Icon;
            return (
              <BentoCard
                key={card.id}
                icon={<Icon aria-hidden="true" />}
                title={
                  <span className="inline-flex flex-wrap items-center gap-2">
                    <span>{card[`title_${lang}`]}</span>
                    <Badge tone="neutral" size="sm">{card[`tag_${lang}`]}</Badge>
                  </span>
                }
                description={
                  <span className="flex flex-col gap-1 mt-1">
                    <span className="font-medium text-foreground">{card[`delta_${lang}`]}</span>
                    <span>{card[`summary_${lang}`]}</span>
                  </span>
                }
                visual={<ComparisonVisual card={card} t={t} />}
                href={card.href}
                cta={card[`cta_${lang}`]}
              />
            );
          })}
        </BentoGrid>
      </section>

      <section aria-label={t("专题视图", "Evaluation views")}>
        <div className="section-heading">
          <h2>{t("按专题深入", "Explore by track")}</h2>
          <a href="/results?view=archive#runs" className="inline-flex items-center gap-1">
            {t("查看完整历史运行归档", "Browse raw run archive")}
            <ArrowUpRight className="size-3.5" aria-hidden="true" />
          </a>
        </div>
        <div className="track-portal-grid">
          {QUICK_NAV.map((item) => (
            <Card key={item.href} as="article" interactive>
              <CardHeader
                titleAs="h3"
                title={<a href={item.href}>{item[`title_${lang}`]}</a>}
                action={<Badge tone="neutral" size="sm">{item[`badge_${lang}`]}</Badge>}
              />
              <CardContent>
                <p className="text-muted-foreground">{item[`desc_${lang}`]}</p>
              </CardContent>
              <CardFooter>
                <span className="inline-flex items-center gap-1 font-medium text-primary">
                  {t("打开专题", "Explore")}
                  <ArrowUpRight className="size-3.5" aria-hidden="true" />
                </span>
              </CardFooter>
            </Card>
          ))}
        </div>
      </section>

      <section className="overview-split" aria-label={t("变更摘要与题库构成", "Change recap and dataset composition")}>
        <ChangeSummary
          title={t("关键实测提升", "Verified milestone gains")}
          period={t("最新验证周期", "Latest verified")}
          changes={changes}
        />
        {site && !site.unavailable ? (
          <CompactBreakdown
            title={t("评测题库来源构成", "Dataset source composition")}
            totalLabel={t("公开与留出题目总计", "Total catalog questions")}
            items={breakdownItems.length ? breakdownItems : [{ id: "empty", label: t("暂无题目", "No datasets"), value: 0 }]}
            format={(n) => number(Math.round(n))}
            footer={t(`${site.datasets.length} 个数据集 · ${site.frameworks.length} 套评测框架`, `${site.datasets.length} datasets · ${site.frameworks.length} frameworks`)}
          />
        ) : (
          <Card>
            <CardHeader title={t("评测题库来源构成", "Dataset source composition")} />
            <CardContent>
              <Loading label={t("正在加载题库统计", "Loading dataset catalog")}>
                <div className="flex flex-col gap-3">
                  <Skeleton width="45%" height={26} />
                  <Skeleton width="100%" height={10} />
                  <Skeleton width="80%" height={14} />
                </div>
              </Loading>
            </CardContent>
          </Card>
        )}
      </section>

      {site && !site.unavailable && (
        <section aria-label={t("题库与框架概览", "Dataset and framework overview")}>
          <div className="section-heading">
            <h2>{t("评测题库与方法", "Datasets & methodology")}</h2>
            <a href="/datasets" className="inline-flex items-center gap-1">
              {t("浏览全部题目", "Browse all datasets")}
              <ArrowUpRight className="size-3.5" aria-hidden="true" />
            </a>
          </div>

          <div id="set-stats" className="set-stats-grid">
            <div className="stat">
              <b>{number(total.shown)}</b>
              <span>{t("公开题目", "Public questions")}</span>
            </div>
            <div className="stat">
              <b>{number(total.holdout_hidden)}</b>
              <span>{t("留出集（不公开）", "Held out (hidden)")}</span>
            </div>
            <div className="stat">
              <b>{number(total.confirmed)}</b>
              <span>{t("已人审确认", "Human-reviewed")}</span>
            </div>
            <div className="stat">
              <b>{number(site.datasets.length)}</b>
              <span>{t("个数据集", "Datasets")}</span>
            </div>
            <div className="stat">
              <b>{number(site.frameworks.length)}</b>
              <span>{t("套评测框架", "Frameworks")}</span>
            </div>
          </div>

          <div className="category-chips">
            {Object.entries(cats)
              .sort((a, b) => b[1] - a[1])
              .map(([k, v]) => (
                <a className="category-chip-link" href={`/datasets?category=${encodeURIComponent(k)}`} key={k}>
                  <span>{tr(site.categories?.[k]) || k}</span>
                  <span className="mono">{v}</span>
                </a>
              ))}
          </div>

          <div className="mt-5">
            <Frameworks {...props} compact />
          </div>
        </section>
      )}
    </div>
  );
}
