import React, { useEffect, useMemo, useState } from "react";
import { createRoot } from "react-dom/client";
import { Monitor, Moon, RefreshCw, Sun } from "lucide-react";
import { Badge } from "@/components/ui/badge-clean";
import { Button } from "@/components/ui/button-clean";
import { GridBackground } from "@/components/ui/grid-background";
import { DatasetsView, Frameworks } from "./datasets-view.jsx";
import { Totals, date, number } from "./formatters.js";
import { OverviewShowcase } from "./overview.jsx";
import { ResultsView } from "./results-view.jsx";
import { archivedSelections } from "./selection-info.js";

function useFeed(url, interval = 20000) {
  const [state, setState] = useState({
    data: null,
    error: false,
    loaded: false,
    at: null,
  });
  useEffect(() => {
    let active = true;
    let controller;
    const read = async () => {
      controller?.abort();
      controller = new AbortController();
      const requestController = controller;
      let timedOut = false;
      const deadline = setTimeout(() => {
        timedOut = true;
        requestController.abort();
      }, 15000);
      try {
        const r = await fetch(url, {
          cache: "no-store",
          signal: controller.signal,
        });
        if (!r.ok) throw Error(r.status);
        const data = await r.json();
        if (active)
          setState({ data, error: false, loaded: true, at: new Date() });
      } catch (e) {
        if (active && (e.name !== "AbortError" || timedOut))
          setState((s) => ({
            ...s,
            data: s.data || {
              unavailable: true,
              runs: [],
              datasets: [],
              frameworks: [],
              reports: {},
            },
            error: true,
            loaded: true,
          }));
      } finally {
        clearTimeout(deadline);
      }
    };
    read();
    const timer = setInterval(() => {
      if (!document.hidden) read();
    }, interval);
    const resume = () => {
      if (!document.hidden) read();
    };
    document.addEventListener("visibilitychange", resume);
    return () => {
      active = false;
      controller?.abort();
      clearInterval(timer);
      document.removeEventListener("visibilitychange", resume);
    };
  }, [url, interval]);
  return state;
}

function Mark() {
  return (
    <svg
      viewBox="0 0 24 24"
      width="17"
      height="17"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M4 3v17h17M7 14l5-6 4 3 5-7" />
    </svg>
  );
}

const THEME_MODES = ["system", "light", "dark"];

function applyResolvedTheme(mode) {
  const prefersDark = matchMedia("(prefers-color-scheme: dark)").matches;
  const isDark = mode === "dark" || (mode === "system" && prefersDark);
  document.documentElement.classList.toggle("dark", isDark);
  document.documentElement.dataset.theme = isDark ? "dark" : "light";
}

function App() {
  const [lang, setLang] = useState(() => {
    try {
      return localStorage.getItem("evals-lang") === "en" ? "en" : "zh";
    } catch {
      return "zh";
    }
  });
  const [themeMode, setThemeMode] = useState(() => {
    try {
      const saved = localStorage.getItem("evals-theme");
      return THEME_MODES.includes(saved) ? saved : "system";
    } catch {
      return "system";
    }
  });

  const t = (zh, en) => (lang === "zh" ? zh : en);
  const tr = (v) =>
    typeof v === "object" && v ? v[lang] || v.zh || v.en || "" : v || "";

  const site = useFeed("/api/site.json", 60000);
  const live = useFeed("/api/live.json");
  const archive = useFeed("/api/reports.json", 10000);
  const benchmarks = useFeed("/api/benchmarks.json");

  const page =
    location.pathname === "/datasets"
      ? "datasets"
      : location.pathname === "/results"
        ? "results"
        : "home";

  useEffect(() => {
    document.documentElement.lang = lang;
    document.title = `${t("评测", "Evaluations")} · Agent Runtime`;
    try {
      localStorage.setItem("evals-lang", lang);
    } catch {}
  }, [lang]);

  useEffect(() => {
    applyResolvedTheme(themeMode);
    try {
      localStorage.setItem("evals-theme", themeMode);
    } catch {}
    if (themeMode !== "system") return;
    const mq = matchMedia("(prefers-color-scheme: dark)");
    const listener = () => applyResolvedTheme("system");
    mq.addEventListener("change", listener);
    return () => mq.removeEventListener("change", listener);
  }, [themeMode]);

  const cycleTheme = () => {
    setThemeMode((prev) => THEME_MODES[(THEME_MODES.indexOf(prev) + 1) % THEME_MODES.length]);
  };

  const activeRuns = (live.data?.runs || []).filter((r) => r.status === "running").length;
  const archived = useMemo(
    () => archivedSelections(archive.data, benchmarks.data),
    [archive.data, benchmarks.data],
  );

  const props = {
    lang,
    t,
    tr,
    site: site.data,
    live: live.data,
    archive: archived,
    benchmarks: benchmarks.data,
    useFeed,
  };

  const total = Totals(site.data);

  return (
    <>
      <header className="topbar">
        <div className="nav-inner">
          <a className="brand" href="/" aria-label="Agent Runtime Evals">
            <span className="brand-mark">
              <Mark />
            </span>
            <span>
              Agent Runtime{" "}
              <span className="brand-muted">/ {t("评测", "Evals")}</span>
            </span>
          </a>

          <nav className="main-nav" aria-label={t("主导航", "Main navigation")}>
            {[
              ["home", "/", t("总览", "Overview")],
              ["results", "/results", t("专项评测", "Evaluations")],
              ["datasets", "/datasets", t("数据集与框架", "Datasets")],
            ].map(([key, url, label]) => (
              <a
                key={key}
                href={url}
                aria-current={page === key ? "page" : undefined}
              >
                {label}
              </a>
            ))}
          </nav>

          <div className="nav-actions">
            <span className="nav-live-pill">
              {activeRuns > 0 ? (
                <Badge tone="info" live>
                  {t(`${activeRuns} 个任务运行中`, `${activeRuns} running`)}
                </Badge>
              ) : (
                <Badge tone="success" dot>
                  {t("实时遥测", "Live")}
                </Badge>
              )}
            </span>

            <button
              type="button"
              className="theme-toggle"
              onClick={cycleTheme}
              title={t(
                themeMode === "dark" ? "主题：深色" : themeMode === "light" ? "主题：浅色" : "主题：跟随系统",
                `Theme: ${themeMode}`,
              )}
              aria-label={t("切换明暗主题", "Toggle color theme")}
            >
              {themeMode === "dark" ? (
                <Moon className="size-4" aria-hidden="true" />
              ) : themeMode === "light" ? (
                <Sun className="size-4" aria-hidden="true" />
              ) : (
                <Monitor className="size-4" aria-hidden="true" />
              )}
            </button>

            <div className="language" aria-label="Language">
              <button
                type="button"
                className="lang-btn"
                onClick={() => setLang("zh")}
                aria-pressed={lang === "zh"}
                data-set-lang="zh"
              >
                中文
              </button>
              <button
                id="lang"
                type="button"
                className="lang-btn"
                onClick={() => setLang("en")}
                aria-pressed={lang === "en"}
                data-set-lang="en"
              >
                English
              </button>
            </div>
          </div>
        </div>
      </header>

      <GridBackground
        size={44}
        speed={page === "home" ? 4 : 0}
        fade={72}
        className="hero-shell"
      >
        <section className="hero-inner">
          <div className="hero-eyebrow">
            <Badge tone="purple" size="sm">Agent Runtime</Badge>
            <span>/</span>
            <span>
              {t(
                page === "home"
                  ? "评测概览"
                  : page === "results"
                    ? "评测结果"
                    : "数据集与框架",
                page === "home"
                  ? "Evaluation overview"
                  : page === "results"
                    ? "Evaluation results"
                    : "Datasets & frameworks",
              )}
            </span>
          </div>
          <h1 className="hero-title">
            {page === "home"
              ? t("Agent Runtime 评测", "Agent Runtime evaluations")
              : page === "results"
                ? t("每次评测，结果可查。", "Every evaluation, in detail.")
                : t("从题目到评分，公开可查。", "From questions to scores.")}
          </h1>
          <p className="hero-lead">
            {page === "home"
              ? t(
                  "查看智能体在规划、代码、工具调用与检索任务上的表现，追踪实时评测进度，审查数据来源与评分方法。",
                  "Explore performance across planning, coding, tool use and retrieval. Follow live evaluation progress and inspect datasets and scoring methods.",
                )
              : page === "results"
                ? t(
                    "实时进度、能力矩阵、消融对照与费用汇总。按评测专题、模型和数据切分可审计追溯。",
                    "Live progress, capability matrix, ablation comparisons and cost. Explore results by track, model and evaluation split.",
                  )
                : t(
                    "浏览公开题目、参考答案及来源；留出集仅展示数量，用于独立验证。",
                    "Browse public questions, reference answers and sources. Held-out questions are counted but kept private for independent validation.",
                  )}
          </p>
        </section>
      </GridBackground>

      <main>
        {(site.error ||
          live.error ||
          archive.error ||
          site.data?.sync?.stale ||
          live.data?.stale ||
          archive.data?.stale) && (
          <div role="status" className="notice">
            <span>
              {t(
                "部分数据暂时无法更新，已保留最近可用的结果。",
                "Some data could not be refreshed. The latest available results remain visible.",
              )}
            </span>
            <Button
              size="sm"
              variant="secondary"
              icon={<RefreshCw className="size-3.5" aria-hidden="true" />}
              onClick={() => location.reload()}
            >
              {t("重试", "Retry")}
            </Button>
          </div>
        )}

        {page === "home" ? (
          <OverviewShowcase
            t={t}
            lang={lang}
            site={site.data}
            total={total}
            number={number}
            tr={tr}
            Frameworks={Frameworks}
            props={props}
          />
        ) : page === "results" ? (
          <ResultsView {...props} />
        ) : (
          <DatasetsView {...props} />
        )}
      </main>

      <footer>
        <span>Agent Runtime · {t("评测", "Evaluations")}</span>
        <span>
          {t("自动更新", "Updates automatically")}
          {live.at ? ` · ${t("上次检查", "Last checked")} ${date(live.at, lang)}` : ""}
        </span>
        <a href="/datasets">{t("数据与方法", "Data & methodology")}</a>
      </footer>
    </>
  );
}

try {
  const savedTheme = localStorage.getItem("evals-theme");
  applyResolvedTheme(THEME_MODES.includes(savedTheme) ? savedTheme : "system");
} catch {
  applyResolvedTheme("system");
}
createRoot(document.getElementById("root")).render(<App />);
