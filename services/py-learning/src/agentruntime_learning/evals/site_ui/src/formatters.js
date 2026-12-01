export const text = (v) =>
  v == null ? "" : typeof v === "string" ? v : JSON.stringify(v, null, 2);

export const date = (v, lang) =>
  v
    ? new Date(v).toLocaleString(lang === "zh" ? "zh-CN" : "en-GB", {
        month: "short",
        day: "numeric",
        hour: "2-digit",
        minute: "2-digit",
      })
    : "—";

export const number = (v) =>
  typeof v === "number" && Number.isFinite(v)
    ? v.toLocaleString(undefined, { maximumFractionDigits: 3 })
    : "—";

export const pct = (v) =>
  typeof v === "number" && Number.isFinite(v)
    ? `${(v * 100).toFixed(1)}%`
    : "—";

export const dollars = (v) =>
  typeof v === "number" && Number.isFinite(v) ? `$${v.toFixed(2)}` : "—";

export const metricName = {
  resolved_rate: ["解决率", "Resolved"],
  triage_accuracy: ["分诊准确率", "Triage accuracy"],
  verdict_accuracy: ["判定准确率", "Verdict accuracy"],
  shape_match_rate: ["规划匹配率", "Plan match"],
  accuracy: ["准确率", "Accuracy"],
  pass_rate: ["通过率", "Pass rate"],
  success_rate: ["任务成功率", "Task success rate"],
  "act.medium": ["工具执行 · 中等", "Tool use · Medium"],
  "judge.medium": ["判断能力 · 中等", "Judgment · Medium"],
  "plan.medium": ["规划能力 · 中等", "Planning · Medium"],
  "route.low": ["分诊能力 · 基础", "Routing · Basic"],
  "full.probe_pass_rate": ["上下文探针通过率", "Context probe pass rate"],
  mrr: ["平均倒数排名", "MRR"],
  resolved: ["已解决", "Resolved count"],
  passed: ["已通过", "Passed count"],
  selected: ["样本数", "Sample size"],
  score: ["分数", "Score"],
};

export const isRatio = (k) =>
  /(?:_rate|_accuracy|_precision|_recall|_retention)$/.test(k) ||
  [
    "accuracy",
    "precision",
    "recall",
    "f1",
    "mrr",
    "act.medium",
    "judge.medium",
    "plan.medium",
    "route.low",
  ].includes(k);

export const scoreValue = (k, v) => (isRatio(k) ? pct(v) : number(v));

export const sortRuns = (rows) =>
  [...rows].sort((a, b) =>
    String(b.updated_at || b.created_at || "").localeCompare(
      String(a.updated_at || a.created_at || ""),
    ),
  );

export function Totals(site) {
  const all = {
    total: 0,
    shown: 0,
    holdout_hidden: 0,
    confirmed: 0,
    draft: 0,
    original: 0,
    adapted: 0,
    authored: 0,
  };
  for (const d of site?.datasets || []) {
    for (const k of ["total", "shown", "holdout_hidden", "confirmed", "draft"])
      all[k] += d.counts[k] || 0;
    all[d.source_type] += d.counts.total || 0;
  }
  return all;
}

export const fwKinds = [
  ["authored", "自研框架", "In-house"],
  ["standard", "标准框架", "Standard"],
  ["adapted", "适配与扩展", "Adapted"],
];

export const frameworkCopy = {
  "task-loop": [
    "按固定规则评估分诊、规划结构与 Reviewer 判定。支持规则基线、参考答案及真实模型，留出集仅发布汇总结果。",
    "Rule-based evaluation of triage, plan structure and Reviewer decisions. Supports rule baselines, reference answers and live models; held-out results are aggregate-only.",
  ],
  "capability-matrix": [
    "按模型与角色评估组件能力，使用 bootstrap 与收缩估计分数和区间。结果经人审后用于模型能力档案。",
    "Evaluates model capabilities by role, with bootstrap and shrinkage estimates of scores and intervals. Human-reviewed results inform model profiles.",
  ],
  deepeval: [
    "采用 DeepEval 的 G-Eval 与 AnswerRelevancy 评估正确性、相关性和诚实性。裁判调用留有记录，并标记裁判与被测模型同厂商的情况。",
    "Uses DeepEval G-Eval and AnswerRelevancy for correctness, relevance and honesty. Judge calls are recorded and same-vendor pairs are identified.",
  ],
  ragas: [
    "评估记忆检索的命中率、召回率与 MRR，并采用 Ragas 评估上下文精确率和召回率。需要模型裁判的指标单独计算。",
    "Measures retrieval hit rate, recall and MRR, plus context precision and recall with Ragas. Model-judged metrics are computed separately.",
  ],
  "swebench-harness": [
    "在 SWE-bench 官方 Docker 环境运行隐藏测试，按官方口径判定代码问题是否解决。",
    "Runs hidden tests in the official SWE-bench Docker environments and reports resolution using the official grading criteria.",
  ],
  "terminalbench-adapted": [
    "提供工作目录回传后的离线判分，以及 Harbor 原容器判分两条路径。离线路径无法保留工作目录外的状态，结果需结合环境限制解读。",
    "Supports offline grading of returned workspace files and Harbor grading in the original task container. Offline grading cannot preserve state outside the working directory.",
  ],
  "official-templates": [
    "采用公开数据集的官方提示或判分规则。BFCL 适配参数类型并仅覆盖单轮；SimpleQA 同时报告官方口径和“不知道”给予部分分数的口径。",
    "Uses official prompts or scoring rules. BFCL adapts argument types and covers single-turn tasks; SimpleQA reports both official and partial-credit abstention scores.",
  ],
};
