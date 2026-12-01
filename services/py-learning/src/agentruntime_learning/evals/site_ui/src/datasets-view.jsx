import React, { useEffect, useRef, useState } from "react";
import { BookOpenCheck, EyeOff, FolderKanban, Layers, Search, ShieldAlert } from "lucide-react";
import { Badge } from "@/components/ui/badge-clean";
import { Button } from "@/components/ui/button-clean";
import { Card, CardContent, CardHeader } from "@/components/ui/card-clean";
import { CodeBlock } from "@/components/ui/code-block-clean";
import { EmptyState } from "@/components/ui/empty-state-clean";
import { Loading, Skeleton } from "@/components/ui/skeleton-clean";
import { StatCard } from "@/components/ui/stat-card-clean";
import { Totals, fwKinds, frameworkCopy, text } from "./formatters.js";

export function Frameworks({ site, t, tr, compact = false }) {
  return (
    <div id="frameworks" className="frameworks">
      {fwKinds.map(([kind, zh, en]) => {
        const frameworks = (site?.frameworks || []).filter(
          (f) => f.kind === kind,
        );
        return (
          <Card as="section" key={kind} className="framework-group">
            <CardHeader
              titleAs="h3"
              title={t(zh, en)}
              action={<Badge count={frameworks.length} tone="neutral" aria-label={`${frameworks.length}`} />}
            />
            <CardContent>
              {compact ? (
                <p className="text-muted-foreground leading-relaxed">
                  {frameworks
                    .map((f) =>
                      tr(f.title)
                        .replace(/（.*?）|\(.*?\)/g, "")
                        .trim(),
                    )
                    .join(" · ") || "—"}
                </p>
              ) : (
                frameworks.map((f) => (
                  <details key={f.id} className="framework-item">
                    <summary>
                      {tr(f.title)
                        .replace(/（.*?）|\(.*?\)/g, "")
                        .trim()}
                    </summary>
                    <div className="framework-detail">
                      <p>
                        {frameworkCopy[f.id]
                          ? t(...frameworkCopy[f.id])
                          : tr(f.what)}
                      </p>
                      <small>
                        {t("适用数据集", "Datasets")}:{" "}
                        {(f.used_by || [])
                          .map(
                            (id) =>
                              tr(
                                site.datasets.find((d) => d.name === id)?.title,
                              ) || id,
                          )
                          .join(" · ")}
                      </small>
                    </div>
                  </details>
                ))
              )}
            </CardContent>
          </Card>
        );
      })}
    </div>
  );
}

function SafeLink({ href, children }) {
  return /^https:\/\//.test(href || "") ? (
    <a href={href} rel="noopener noreferrer" target="_blank">
      {children}
    </a>
  ) : (
    <>{children}</>
  );
}

function Block({ b, t, tr }) {
  const items = b.items || [];
  return (
    <section className={`blk blk-${b.type}`}>
      {b.label && <h4>{tr(b.label)}</h4>}
      {b.type === "text" ? (
        b.mono ? (
          <CodeBlock code={String(b.text ?? "")} wrap maxHeight={420} />
        ) : (
          <div className="prose">{b.text}</div>
        )
      ) : b.type === "candidates" ? (
        <div className={b.columns ? "candidates columns" : "candidates"}>
          {items.map((c, i) => (
            <div className="candidate" key={i}>
              <div className="candidate-head">
                <strong>{tr(c.label)}</strong>
                {c.mark && (
                  <Badge tone="success" size="sm">
                    {c.mark === "better"
                      ? t("更优回答", "Preferred")
                      : t("正确答案", "Correct answer")}
                  </Badge>
                )}
              </div>
              <div className="prose">{c.text}</div>
            </div>
          ))}
        </div>
      ) : b.type === "fields" ? (
        <dl>
          {items.map((f, i) => (
            <React.Fragment key={i}>
              <dt>{tr(f.key)}</dt>
              <dd>
                <SafeLink href={f.href}>{tr(f.value)}</SafeLink>
              </dd>
            </React.Fragment>
          ))}
        </dl>
      ) : b.type === "messages" ? (
        items.map((m, i) => (
          <div className="message" key={i}>
            <Badge tone="neutral" size="sm">{m.role}</Badge>
            <div className="prose">{m.content}</div>
          </div>
        ))
      ) : b.type === "tools" ? (
        items.map((x, i) => (
          <details key={i} className="mt-2">
            <summary>
              <code>{x.name}</code> {x.description}
            </summary>
            <div className="mt-2">
              <CodeBlock language="json" code={text(x.parameters)} wrap maxHeight={360} />
            </div>
          </details>
        ))
      ) : b.type === "calls" ? (
        items.map((c, i) => (
          <div key={i} className="mt-2">
            <CodeBlock language="json" filename={c.name} code={text(c)} wrap maxHeight={360} />
          </div>
        ))
      ) : b.type === "list" ? (
        <ul className="list-disc pl-5 space-y-1">
          {items.map((s, i) => (
            <li key={i}>
              <SafeLink href={s}>{s}</SafeLink>
            </li>
          ))}
        </ul>
      ) : (
        <CodeBlock language="json" code={text(b.value)} wrap maxHeight={420} />
      )}
    </section>
  );
}

function Question({ item: i, t, tr, status, reviewLabel, groupLabel }) {
  const [open, setOpen] = useState(false);
  const sum = i.view?.summary;
  return (
    <details className="row" onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary>
        <div className="question-copy">
          <span className="question-id mono">{i.id}</span>
          <div className="q">{sum ? tr(sum.question) : i.question || i.id}</div>
          <span className="answer-preview">
            {sum ? tr(sum.answer) : text(i.answer)}
          </span>
        </div>
        <div className="tags">
          <Badge tone={status === "draft" ? "warning" : status === "confirmed" ? "success" : "neutral"} size="sm">
            {reviewLabel(status)}
          </Badge>
          <Badge tone="neutral" size="sm">{groupLabel("source_type", i.source_type)}</Badge>
          <span className="source-label">
            {i.source?.dataset ||
              i.source?.work_item ||
              groupLabel("dataset", i.dataset)}
          </span>
        </div>
      </summary>
      {open && (
        <div className="body">
          <dl>
            <dt>{t("数据集", "Dataset")}</dt>
            <dd>{groupLabel("dataset", i.dataset)}</dd>
            <dt>{t("框架", "Framework")}</dt>
            <dd>{groupLabel("framework", i.framework)}</dd>
            <dt>{t("来源", "Source")}</dt>
            <dd>
              <SafeLink href={i.source?.url}>
                {[
                  i.source?.dataset,
                  i.source?.source_id || i.source?.instance_id,
                  i.source?.revision,
                  i.source?.work_item,
                ]
                  .filter(Boolean)
                  .join(" · ") ||
                  i.source?.url ||
                  "—"}
              </SafeLink>
            </dd>
            {i.source?.license && (
              <>
                <dt>{t("许可证", "License")}</dt>
                <dd>{i.source.license}</dd>
              </>
            )}
            {i.review?.confirmed_by && (
              <>
                <dt>{t("人审", "Review")}</dt>
                <dd>
                  {i.review.confirmed_by} · {i.review.confirmed_at}
                </dd>
              </>
            )}
          </dl>
          {i.view ? (
            (i.view.blocks || []).map((b, n) => (
              <Block key={n} b={b} t={t} tr={tr} />
            ))
          ) : (
            <>
              <h4>{t("题目", "Question")}</h4>
              <CodeBlock code={String(i.question ?? "")} wrap maxHeight={420} />
              <h4>{t("参考答案与标注", "Reference answer & labels")}</h4>
              <CodeBlock code={text(i.answer)} wrap maxHeight={420} />
              {i.detail?.rubric && (
                <>
                  <h4>{t("评分标准", "Scoring rubric")}</h4>
                  <CodeBlock code={text(i.detail.rubric)} wrap maxHeight={420} />
                </>
              )}
              <details className="mt-3">
                <summary>{t("完整用例", "Full case")}</summary>
                <div className="mt-2">
                  <CodeBlock language="json" code={text(i.detail)} wrap maxHeight={420} />
                </div>
              </details>
            </>
          )}
          <details className="provenance">
            <summary>{t("完整来源信息", "Full provenance")}</summary>
            <div className="mt-2">
              <CodeBlock language="json" code={text(i.source)} wrap maxHeight={360} />
            </div>
          </details>
        </div>
      )}
    </details>
  );
}

export function DatasetsView(p) {
  const { t, tr, site } = p;
  const [items, setItems] = useState(null);
  const [failed, setFailed] = useState([]);
  const [query, setQuery] = useState("");
  const [grouping, setGrouping] = useState(
    () => new URLSearchParams(location.search).get("group") || "eval_category",
  );
  const [status, setStatus] = useState("");
  const [category, setCategory] = useState(
    () => new URLSearchParams(location.search).get("category") || "",
  );
  const datasetCache = useRef(new Map());
  const searchRef = useRef(null);
  const groupingRef = useRef(null);

  // Sync programmatic DOM events (`new Event("input")` / `new Event("change")` used by automated probes)
  useEffect(() => {
    const el = searchRef.current;
    if (!el) return;
    const onInput = (e) => setQuery(e.target.value);
    el.addEventListener("input", onInput);
    return () => el.removeEventListener("input", onInput);
  }, []);

  useEffect(() => {
    const el = groupingRef.current;
    if (!el) return;
    const onChange = (e) => setGrouping(e.target.value);
    el.addEventListener("change", onChange);
    return () => el.removeEventListener("change", onChange);
  }, []);

  useEffect(() => {
    if (!site) return;
    let active = true;
    const controller = new AbortController();
    const parts = new Array(site.datasets.length);
    let next = 0;
    const worker = async () => {
      while (next < site.datasets.length && active) {
        const index = next++;
        const ds = site.datasets[index];
        try {
          const response = await fetch(
            `/api/datasets/${encodeURIComponent(ds.name)}.json`,
            { signal: controller.signal },
          );
          if (!response.ok) throw Error(response.status);
          const data = await response.json();
          datasetCache.current.set(ds.name, data.items || []);
          parts[index] = { items: data.items || [] };
        } catch {
          parts[index] = {
            failed: ds.name,
            items: datasetCache.current.get(ds.name) || [],
          };
        }
      }
    };
    Promise.all(
      Array.from({ length: Math.min(4, site.datasets.length) }, worker),
    ).then(() => {
      if (active) {
        setItems(parts.flatMap((part) => part.items));
        setFailed(parts.filter((part) => part.failed).map((part) => part.failed));
      }
    });
    return () => {
      active = false;
      controller.abort();
    };
  }, [site]);

  const total = Totals(site);
  const loadingCatalog = !site || site.unavailable;
  const review = (i) =>
    ["confirmed", "original"].includes(i.review?.status)
      ? i.review.status
      : "draft";
  const reviewLabel = (k) =>
    ({
      confirmed: t("已人审", "Reviewed"),
      original: t("官方原题", "Official"),
      draft: t("待人审", "Awaiting review"),
    })[k] || k;
  const groupLabel = (kind, key) =>
    kind === "review"
      ? reviewLabel(key)
      : kind === "dataset"
        ? tr(site?.datasets.find((d) => d.name === key)?.title) || key
        : kind === "framework"
          ? tr(site?.frameworks.find((f) => f.id === key)?.title) || key
          : tr(
              (site?.[
                kind === "eval_category" ? "categories" : "source_types"
              ] || {})[key],
            ) || key;

  const filtered = (items || []).filter(
    (i) =>
      (!status || review(i) === status) &&
      (!category || i.eval_category === category) &&
      `${i.id} ${i.question} ${text(i.answer)} ${text(i.source)}`
        .toLowerCase()
        .includes(query.toLowerCase()),
  );
  const groups = new Map();
  for (const i of filtered) {
    const key = grouping === "review" ? review(i) : i[grouping] || "—";
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(i);
  }

  return (
    <>
      <div className="kpi-grid dataset-stats">
        <StatCard
          icon={<Layers className="size-4" aria-hidden="true" />}
          label={t("全部题目", "Total questions")}
          value={loadingCatalog ? "—" : total.total}
          loading={loadingCatalog}
        />
        <StatCard
          icon={<BookOpenCheck className="size-4" aria-hidden="true" />}
          label={t("公开题目", "Public questions")}
          value={loadingCatalog ? "—" : total.shown}
          loading={loadingCatalog}
        />
        <StatCard
          icon={<EyeOff className="size-4" aria-hidden="true" />}
          label={t("留出集", "Held out")}
          value={loadingCatalog ? "—" : total.holdout_hidden}
          loading={loadingCatalog}
        />
        <StatCard
          icon={<ShieldAlert className="size-4" aria-hidden="true" />}
          label={t("待人审", "Awaiting review")}
          value={loadingCatalog ? "—" : total.draft}
          loading={loadingCatalog}
        />
      </div>

      <div className="section-heading">
        <h2>{t("测试框架", "Evaluation frameworks")}</h2>
        <span className="muted">
          {site?.frameworks.length || "—"} {t("套框架", "frameworks")}
        </span>
      </div>
      <Frameworks {...p} />

      <div className="section-heading">
        <h2>{t("公开题库", "Question explorer")}</h2>
        <a href="/api/site.json">{t("数据目录 JSON", "Catalog JSON")} ↗</a>
      </div>

      <div className="category-tabs" aria-label={t("评测类别", "Evaluation categories")}>
        <Button
          size="sm"
          variant={!category ? "primary" : "secondary"}
          onClick={() => setCategory("")}
        >
          {t("全部", "All")}
        </Button>
        {Object.entries(site?.categories || {}).map(([key, label]) => (
          <Button
            key={key}
            size="sm"
            variant={category === key ? "primary" : "ghost"}
            onClick={() => setCategory(key)}
          >
            {tr(label)}
          </Button>
        ))}
      </div>

      <div className="filterbar dataset-filters">
        <div className="native-field-wrap">
          <span className="native-field-icon" aria-hidden="true">
            <Search className="size-4" />
          </span>
          <input
            ref={searchRef}
            id="search"
            type="search"
            className="native-input with-icon"
            aria-label={t("搜索题目、答案、来源", "Search questions, answers, sources")}
            placeholder={t("搜索题目、答案、来源…", "Search questions, answers, sources…")}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
        </div>
        <select
          ref={groupingRef}
          id="grouping"
          className="native-select"
          aria-label={t("分组方式", "Group by")}
          value={grouping}
          onChange={(e) => setGrouping(e.target.value)}
        >
          <option value="eval_category">{t("按评测类别", "By category")}</option>
          <option value="dataset">{t("按数据集", "By dataset")}</option>
          <option value="source_type">{t("按来源", "By source")}</option>
          <option value="framework">{t("按框架", "By framework")}</option>
          <option value="review">{t("按人审状态", "By review status")}</option>
        </select>
        <select
          id="status"
          className="native-select"
          aria-label={t("人审状态", "Review status")}
          value={status}
          onChange={(e) => setStatus(e.target.value)}
        >
          <option value="">{t("全部人审状态", "All review statuses")}</option>
          <option value="confirmed">{reviewLabel("confirmed")}</option>
          <option value="original">{reviewLabel("original")}</option>
          <option value="draft">{reviewLabel("draft")}</option>
        </select>
      </div>

      <div id="shown" className="section-caption">
        <span>
          {t(
            `显示 ${filtered.length} 道公开题目`,
            `${filtered.length} public questions shown`,
          )}
        </span>
        <span>
          {t(
            `${total.holdout_hidden} 道留出题不公开`,
            `${total.holdout_hidden} held-out questions remain private`,
          )}
        </span>
      </div>

      {failed.length > 0 && (
        <div role="status" className="notice">
          {t(
            `${failed.length} 个数据集暂时无法加载，稍后将自动重试。`,
            `${failed.length} datasets could not be loaded. Retrying automatically.`,
          )}
        </div>
      )}

      {!items ? (
        <Loading label={t("正在读取公开题库", "Loading question catalog")}>
          <div className="flex flex-col gap-3 py-4">
            <Skeleton width="35%" height={18} />
            <Skeleton width="100%" height={68} />
            <Skeleton width="100%" height={68} />
            <Skeleton width="100%" height={68} />
          </div>
        </Loading>
      ) : (
        <div id="groups">
          {[...groups]
            .sort((a, b) =>
              groupLabel(grouping, a[0]).localeCompare(
                groupLabel(grouping, b[0]),
              ),
            )
            .map(([k, rows]) => (
              <section className="group" key={k}>
                <h3>
                  <span>{groupLabel(grouping, k)}</span>
                  <Badge count={rows.length} tone="neutral" aria-label={`${rows.length}`} />
                </h3>
                {rows.map((i) => (
                  <Question
                    key={`${i.dataset}/${i.id}`}
                    item={i}
                    {...p}
                    reviewLabel={reviewLabel}
                    status={review(i)}
                    groupLabel={groupLabel}
                  />
                ))}
              </section>
            ))}
          {!filtered.length && (
            <EmptyState
              icon={<FolderKanban className="size-4" />}
              title={t("没有找到匹配的题目", "No matching questions")}
              text={t("请调整搜索关键词或筛选条件。", "Try clearing your search or changing the filters.")}
              action={
                <Button
                  size="sm"
                  variant="secondary"
                  onClick={() => {
                    setQuery("");
                    setStatus("");
                    setCategory("");
                  }}
                >
                  {t("重置筛选", "Reset filters")}
                </Button>
              }
            />
          )}
        </div>
      )}
    </>
  );
}
