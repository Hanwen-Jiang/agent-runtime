"use client";

/**
 * PrequelUI Animate — MIT — https://prequeluianimate.terravidhal.me
 */

import * as React from "react";
import {
  AnimatePresence,
  animate,
  motion,
  useMotionValue,
  useReducedMotion,
  useTransform,
} from "motion/react";
import {
  AreaChart,
  ArrowDownRight,
  ArrowUpRight,
  BarChart3,
  LineChart,
  Sparkles,
} from "lucide-react";

type ClassValue = string | number | null | false | undefined;

function cn(...inputs: ClassValue[]): string {
  return inputs.filter(Boolean).join(" ");
}

const subscribe = () => () => {};

function useHydratedReducedMotion() {
  const reduce = useReducedMotion() ?? false;
  const mounted = React.useSyncExternalStore(
    subscribe,
    () => true,
    () => false,
  );
  return mounted ? reduce : false;
}

const EASE: [number, number, number, number] = [0.22, 1, 0.36, 1];

function clamp(value: number, min: number, max: number) {
  return Math.min(max, Math.max(min, value));
}

type Point = { x: number; y: number };

function smoothPath(points: Point[]) {
  if (points.length === 0) return "";
  const first = points[0]!;
  if (points.length === 1) return `M ${first.x} ${first.y}`;
  let d = `M ${first.x} ${first.y}`;
  for (let index = 0; index < points.length - 1; index++) {
    const current = points[index]!;
    const next = points[index + 1]!;
    const midX = (current.x + next.x) / 2;
    d += ` C ${midX} ${current.y}, ${midX} ${next.y}, ${next.x} ${next.y}`;
  }
  return d;
}

export type StatsSummaryItem = {
  /** Short label for the figure. */
  label: string;
  /** Preformatted figure shown under the chart. */
  value: string;
};

export type StatsSeriesTone =
  | "primary"
  | "sky"
  | "violet"
  | "emerald"
  | "amber"
  | "rose"
  | "muted";

export type StatsMarkerTone = "primary" | "amber" | "emerald" | "rose";

export type StatsSeries = {
  /** Stable identifier used as the React key. */
  id?: string;
  /** Legend label for the series. */
  label: string;
  /** Samples drawn for the series. */
  points: number[];
  /** Accent used for the stroke, fill, legend dot and bars. @default the tab accent */
  tone?: StatsSeriesTone;
  /** Draw the series as a dashed line. @default false */
  dashed?: boolean;
  /** Fill the area under this series in area mode. @default true for the first series */
  area?: boolean;
};

export type StatsMarker = {
  /** Sample index the annotation is anchored to. */
  index: number;
  /** Short caption shown over the marker line. */
  label: string;
  /** Accent used by the line and the caption. @default "primary" */
  tone?: StatsMarkerTone;
};

export type StatsPeriod = {
  /** Stable identifier used by the tabs. */
  id: string;
  /** Label shown inside the tab. */
  label: string;
  /** Headline value for the period. */
  value: number;
  /** Percentage change versus the previous period. */
  delta: number;
  /** Samples used to draw the headline metric, the peak and the average. */
  points: number[];
  /** Additional series drawn on the same plot, e.g. revenue by channel. */
  series?: StatsSeries[];
  /** Optional previous-period samples drawn as a dashed comparison line. */
  previous?: number[];
  /** Optional labels for each sample, used by the axis and the tooltip. */
  labels?: string[];
  /** Optional caption under the metric row. */
  hint?: string;
  /** Per-period goal, overriding the top-level `goal` prop. */
  goal?: number;
  /** Per-period annotations, overriding the top-level `markers` prop. */
  markers?: StatsMarker[];
  /** Per-period summary figures, overriding the top-level `footer` prop. */
  footer?: StatsSummaryItem[];
};

export type StatsChartTabsVariant = "card" | "glass" | "plain";

export type StatsChartTabsChart = "area" | "line" | "bars";

const CHART_TYPES: StatsChartTabsChart[] = ["area", "line", "bars"];

const CHART_LABELS: Record<StatsChartTabsChart, string> = {
  area: "Area",
  line: "Line",
  bars: "Bars",
};

function ChartTypeIcon({
  chart,
  className,
}: {
  chart: StatsChartTabsChart;
  className?: string;
}) {
  if (chart === "bars") {
    return <BarChart3 className={className} aria-hidden="true" />;
  }
  if (chart === "line") {
    return <LineChart className={className} aria-hidden="true" />;
  }
  return <AreaChart className={className} aria-hidden="true" />;
}

export type StatsChartTabsProps = Omit<React.ComponentProps<"div">, "onChange"> & {
  /** Chart title. */
  title: string;
  /** Optional sentence under the title. */
  description?: string;
  /** Accent used by the default series, the tabs and the glow. @default "primary" */
  accent?: StatsSeriesTone;
  /** Legend label for the headline series. @default "Current" */
  currentLabel?: string;
  /** Periods rendered as tabs. At least one is required. */
  periods: StatsPeriod[];
  /** Period selected on first render. @default the first period */
  defaultPeriod?: string;
  /** Controlled period id. Leave undefined to let the component own the state. */
  period?: string;
  /** Rendered before the headline value. */
  prefix?: string;
  /** Rendered after the headline value. */
  suffix?: string;
  /** Decimal places for the value and axis labels. @default 0 */
  decimals?: number;
  /** Format large values with compact notation. @default false */
  compact?: boolean;
  /** BCP 47 locale used by the number formatter. @default "en-US" */
  locale?: string;
  /** Reference value drawn as a dashed line. */
  goal?: number;
  /** Caption shown over the goal line. @default "Goal" */
  goalLabel?: string;
  /** Chart treatment on first render. @default "area" */
  chart?: StatsChartTabsChart;
  /** Height of the plot, in pixels. @default 180 */
  chartHeight?: number;
  /** Small figures rendered under the plot. */
  footer?: StatsSummaryItem[];
  /** Override the headline formatter. */
  valueFormatter?: (value: number) => string;
  /** Override the axis tick formatter. Defaults to compact notation. */
  axisFormatter?: (value: number) => string;
  /** Called when the visitor chooses another period. */
  onPeriodChange?: (period: StatsPeriod) => void;
  /** Render a skeleton while data is loading. @default false */
  loading?: boolean;
  /** Render an empty state instead of the metric and chart. @default false */
  empty?: boolean;
  /** Text shown in the empty state. @default "No data for this period" */
  emptyLabel?: string;
  /** Surface treatment. @default "card" */
  variant?: StatsChartTabsVariant;
  /** Draw the previous-period samples when a period provides them. @default true */
  showComparison?: boolean;
  /** Caption for the comparison series. @default "Previous" */
  comparisonLabel?: string;
  /** Draw horizontal grid lines and tick labels. @default true */
  showGrid?: boolean;
  /** Draw the y-axis labels. @default true */
  showAxis?: boolean;
  /** Draw the current/previous legend when a comparison exists. @default true */
  showLegend?: boolean;
  /** Ring the highest sample and show the peak insight. @default true */
  showPeak?: boolean;
  /** Show a hover and keyboard tooltip over the plot. @default true */
  showTooltip?: boolean;
  /** Sample inspected on first render, so a static capture shows the tooltip. */
  defaultActiveIndex?: number;
  /** Event annotations drawn as labelled vertical lines. */
  markers?: StatsMarker[];
  /** Draw the annotations provided by the period or the `markers` prop. @default true */
  showMarkers?: boolean;
  /** Draw a dashed line for the period average. @default false */
  showAverage?: boolean;
  /** Caption shown over the average line. @default "Average" */
  averageLabel?: string;
  /** Show the computed peak sentence under the metric. @default true */
  showInsight?: boolean;
  /** Let the visitor switch between area, line and bars. @default false */
  showChartSwitcher?: boolean;
  /** Called when the visitor switches the chart treatment. */
  onChartChange?: (chart: StatsChartTabsChart) => void;
  /** Unit appended to the delta badge. @default "%" */
  deltaSuffix?: string;
  /**
   * Treat a falling value as positive, for metrics where lower is better.
   * @default false
   */
  invertDelta?: boolean;
};

function AnimatedValue({
  value,
  formatter,
  reduce,
  className,
}: {
  value: number;
  formatter: (value: number) => string;
  reduce: boolean;
  className?: string;
}) {
  const motionValue = useMotionValue(value);
  const text = useTransform(motionValue, (latest) => formatter(latest));

  React.useEffect(() => {
    if (reduce) {
      motionValue.jump(value);
      return;
    }
    const controls = animate(motionValue, value, {
      duration: 0.7,
      ease: EASE,
    });
    return () => controls.stop();
  }, [motionValue, reduce, value]);

  return <motion.span className={cn("tabular-nums", className)}>{text}</motion.span>;
}

type Coordinate = { x: number; y: number; value: number; index: number };

type SeriesGeometry = {
  id: string;
  label: string;
  tone: StatsSeriesTone;
  dashed: boolean;
  area: boolean;
  points: number[];
  coords: Coordinate[];
  line: string;
  areaPath: string;
  bars: number[];
};

type Geometry = {
  series: SeriesGeometry[];
  ticks: { value: number; y: number }[];
  goalY: number | null;
  averageY: number | null;
  average: number;
  peakIndex: number;
  peak: Coordinate;
  last: Coordinate;
};

function buildGeometry(
  series: StatsSeries[],
  averagePoints: number[],
  goal: number | undefined,
  width: number,
  height: number,
): Geometry | null {
  const drawable = series.filter((item) => item.points.length > 1);
  if (drawable.length === 0) return null;
  const domain = drawable.flatMap((item) => item.points);
  if (goal !== undefined && Number.isFinite(goal)) domain.push(goal);
  const min = Math.min(...domain);
  const max = Math.max(...domain);
  const span = max - min || 1;
  const pad = clamp(height * 0.09, 10, 18);

  const padX = 8;
  const toY = (value: number) =>
    height - pad - ((value - min) / span) * (height - pad * 2);

  const geometries: SeriesGeometry[] = drawable.map((item, order) => {
    const coords = item.points.map((value, index) => ({
      x: padX + (index / Math.max(1, item.points.length - 1)) * (width - padX * 2),
      y: toY(value),
      value,
      index,
    }));
    const line = smoothPath(coords);
    const firstX = coords[0]?.x ?? padX;
    const lastX = coords[coords.length - 1]?.x ?? width - padX;
    return {
      id: item.id ?? `series-${order}`,
      label: item.label,
      tone: item.tone ?? "primary",
      dashed: item.dashed ?? false,
      area: item.area ?? order === 0,
      points: item.points,
      coords,
      line,
      areaPath: `${line} L ${lastX} ${height} L ${firstX} ${height} Z`,
      bars: item.points.map((value) => 0.08 + ((value - min) / span) * 0.92),
    };
  });

  const ticks = Array.from({ length: 5 }, (_, index) => {
    const value = min + (span * index) / 4;
    return { value, y: toY(value) };
  });

  let peakIndex = 0;
  for (let index = 1; index < averagePoints.length; index++) {
    if (averagePoints[index]! > averagePoints[peakIndex]!) peakIndex = index;
  }

  const average =
    averagePoints.reduce((total, value) => total + value, 0) /
    Math.max(1, averagePoints.length);
  const primary = geometries[0]!;
  const safePeak = clamp(peakIndex, 0, primary.coords.length - 1);

  return {
    series: geometries,
    ticks,
    goalY: goal === undefined || !Number.isFinite(goal) ? null : toY(goal),
    averageY: toY(average),
    average,
    peakIndex: safePeak,
    peak: primary.coords[safePeak] ?? primary.coords[0]!,
    last: primary.coords[primary.coords.length - 1]!,
  };
}

const SERIES_TONES: Record<
  StatsSeriesTone,
  { text: string; dot: string; bar: string; pill: string }
> = {
  primary: {
    text: "text-primary",
    dot: "bg-primary",
    bar: "bg-gradient-to-t from-primary/20 via-primary/55 to-primary",
    pill: "bg-primary/10 text-primary",
  },
  sky: {
    text: "text-sky-500 dark:text-sky-400",
    dot: "bg-sky-500 dark:bg-sky-400",
    bar: "bg-gradient-to-t from-sky-500/20 via-sky-500/55 to-sky-500 dark:to-sky-400",
    pill: "bg-sky-500/10 text-sky-600 dark:text-sky-400",
  },
  violet: {
    text: "text-violet-500 dark:text-violet-400",
    dot: "bg-violet-500 dark:bg-violet-400",
    bar: "bg-gradient-to-t from-violet-500/20 via-violet-500/55 to-violet-500 dark:to-violet-400",
    pill: "bg-violet-500/10 text-violet-600 dark:text-violet-400",
  },
  emerald: {
    text: "text-emerald-500 dark:text-emerald-400",
    dot: "bg-emerald-500 dark:bg-emerald-400",
    bar: "bg-gradient-to-t from-emerald-500/20 via-emerald-500/55 to-emerald-500 dark:to-emerald-400",
    pill: "bg-emerald-500/10 text-emerald-600 dark:text-emerald-400",
  },
  amber: {
    text: "text-amber-500 dark:text-amber-400",
    dot: "bg-amber-500 dark:bg-amber-400",
    bar: "bg-gradient-to-t from-amber-500/20 via-amber-500/55 to-amber-500 dark:to-amber-400",
    pill: "bg-amber-500/10 text-amber-600 dark:text-amber-400",
  },
  rose: {
    text: "text-rose-500 dark:text-rose-400",
    dot: "bg-rose-500 dark:bg-rose-400",
    bar: "bg-gradient-to-t from-rose-500/20 via-rose-500/55 to-rose-500 dark:to-rose-400",
    pill: "bg-rose-500/10 text-rose-600 dark:text-rose-400",
  },
  muted: {
    text: "text-muted-foreground",
    dot: "bg-muted-foreground/60",
    bar: "bg-gradient-to-t from-muted-foreground/15 via-muted-foreground/35 to-muted-foreground/60",
    pill: "bg-muted text-muted-foreground",
  },
};

const MARKER_TONES: Record<
  StatsMarkerTone,
  { line: string; pill: string }
> = {
  primary: {
    line: "border-primary/50",
    pill: "bg-primary/10 text-primary",
  },
  amber: {
    line: "border-amber-500/60",
    pill: "bg-amber-500/10 text-amber-600 dark:text-amber-400",
  },
  emerald: {
    line: "border-emerald-500/60",
    pill: "bg-emerald-500/10 text-emerald-600 dark:text-emerald-400",
  },
  rose: {
    line: "border-rose-500/60",
    pill: "bg-rose-500/10 text-rose-600 dark:text-rose-400",
  },
};

function Chart({
  title,
  series,
  points,
  labels,
  goal,
  goalLabel,
  averageLabel,
  chart,
  height,
  reduce,
  gradientId,
  formatValue,
  formatAxis,
  showGrid,
  showAxis,
  showAverage,
  showPeak,
  showTooltip,
  defaultActiveIndex,
  markers,
  showMarkers,
}: {
  title: string;
  series: StatsSeries[];
  points: number[];
  labels?: string[];
  goal?: number;
  goalLabel: string;
  averageLabel: string;
  chart: StatsChartTabsChart;
  height: number;
  reduce: boolean;
  gradientId: string;
  formatValue: (value: number) => string;
  formatAxis: (value: number) => string;
  showGrid: boolean;
  showAxis: boolean;
  showAverage: boolean;
  showPeak: boolean;
  showTooltip: boolean;
  defaultActiveIndex?: number;
  markers?: StatsMarker[];
  showMarkers: boolean;
}) {
  const plotRef = React.useRef<HTMLDivElement>(null);
  const hintId = `${gradientId}-hint`;
  const [width, setWidth] = React.useState(560);
  const [activeIndex, setActiveIndex] = React.useState<number | null>(() =>
    typeof defaultActiveIndex === "number" && points.length > 0
      ? clamp(Math.round(defaultActiveIndex), 0, points.length - 1)
      : null,
  );

  React.useEffect(() => {
    const node = plotRef.current;
    if (!node) return;
    const measure = () => {
      const next = node.getBoundingClientRect().width;
      if (next > 0) setWidth(next);
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(node);
    return () => observer.disconnect();
  }, []);

  const geometry = React.useMemo(
    () => buildGeometry(series, points, goal, width, height),
    [goal, height, points, series, width],
  );

  if (!geometry) return null;

  const primary = geometry.series[0]!;
  const lastIndex = primary.points.length - 1;
  const safeActive =
    activeIndex === null ? null : clamp(activeIndex, 0, lastIndex);
  const active =
    safeActive === null ? null : primary.coords[safeActive] ?? null;
  const previousSeries = geometry.series.find(
    (item) => item.id === "__previous",
  );
  const activePrevious =
    safeActive === null ? null : previousSeries?.points[safeActive] ?? null;
  const activeLabel =
    safeActive === null
      ? ""
      : labels?.[safeActive] ?? `Point ${safeActive + 1}`;
  const activeValue =
    safeActive === null ? null : primary.points[safeActive] ?? null;
  const activeTotal =
    safeActive === null
      ? null
      : geometry.series
          .filter((item) => item.id !== "__previous")
          .reduce((total, item) => total + (item.points[safeActive] ?? 0), 0);
  const headlineValue =
    geometry.series.length > 1 && activeTotal !== null
      ? activeTotal
      : activeValue;
  const activeDelta =
    headlineValue !== null && activePrevious !== null && activePrevious !== 0
      ? ((headlineValue - activePrevious) / Math.abs(activePrevious)) * 100
      : null;

  const markerPoints =
    showMarkers && markers && markers.length > 0
      ? markers
          .filter((marker) => Number.isFinite(marker.index))
          .map((marker) => {
            const index = clamp(Math.round(marker.index), 0, lastIndex);
            const ratio =
              chart === "bars"
                ? primary.points.length === 0
                  ? 0
                  : (index + 0.5) / primary.points.length
                : lastIndex === 0
                  ? 0
                  : index / lastIndex;
            return { ...marker, index, ratio };
          })
      : [];

  const handlePointerMove = (event: React.PointerEvent<HTMLDivElement>) => {
    if (!showTooltip) return;
    const rect = event.currentTarget.getBoundingClientRect();
    if (rect.width <= 0) return;
    const ratio = clamp((event.clientX - rect.left) / rect.width, 0, 1);
    setActiveIndex(Math.round(ratio * lastIndex));
  };

  const handlePointerLeave = () => {
    if (plotRef.current?.contains(document.activeElement)) return;
    setActiveIndex(null);
  };

  const handleKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    if (!showTooltip || points.length === 0) return;
    let next = safeActive ?? lastIndex;
    if (event.key === "ArrowRight") next = clamp(next + 1, 0, lastIndex);
    else if (event.key === "ArrowLeft") next = clamp(next - 1, 0, lastIndex);
    else if (event.key === "Home") next = 0;
    else if (event.key === "End") next = lastIndex;
    else if (event.key === "Escape") {
      event.preventDefault();
      setActiveIndex(null);
      return;
    } else return;
    event.preventDefault();
    setActiveIndex(next);
  };

  const tooltipX =
    chart === "bars"
      ? ((safeActive ?? 0) + 0.5) / Math.max(1, primary.points.length)
      : lastIndex === 0
        ? 0
        : (safeActive ?? 0) / lastIndex;
  const tooltipY =
    chart === "bars"
      ? 1 - (primary.bars[safeActive ?? 0] ?? 1)
      : (active?.y ?? 0) / height;
  const tooltipTranslateX =
    tooltipX <= 0.08 ? "0%" : tooltipX >= 0.92 ? "-100%" : "-50%";
  const tooltipTranslateY =
    tooltipY < 0.32 ? "10px" : "calc(-100% - 10px)";

  const grid = showGrid ? (
    <svg
      viewBox={`0 0 ${width} ${height}`}
      preserveAspectRatio="none"
      className="pointer-events-none absolute inset-0 h-full w-full text-muted-foreground"
      aria-hidden="true"
    >
      {geometry.ticks.map((tick) => (
        <line
          key={`grid-${tick.value}`}
          x1="0"
          x2={width}
          y1={tick.y}
          y2={tick.y}
          stroke="currentColor"
          strokeOpacity="0.12"
          strokeWidth="1"
        />
      ))}
    </svg>
  ) : null;

  const references =
    geometry.goalY !== null || (showAverage && geometry.averageY !== null) ? (
      <svg
        viewBox={`0 0 ${width} ${height}`}
        preserveAspectRatio="none"
        className="pointer-events-none absolute inset-0 h-full w-full"
        aria-hidden="true"
      >
        {showAverage && geometry.averageY !== null ? (
          <line
            x1="0"
            x2={width}
            y1={geometry.averageY}
            y2={geometry.averageY}
            stroke="currentColor"
            strokeOpacity="0.55"
            strokeWidth="1"
            strokeDasharray="2 5"
            className="text-muted-foreground"
          />
        ) : null}
        {geometry.goalY !== null ? (
          <line
            x1="0"
            x2={width}
            y1={geometry.goalY}
            y2={geometry.goalY}
            stroke="currentColor"
            strokeOpacity="0.9"
            strokeWidth="1.5"
            strokeDasharray="6 5"
            className="text-amber-500"
          />
        ) : null}
      </svg>
    ) : null;

  const slotCount = Math.max(
    1,
    ...geometry.series.map((item) => item.points.length),
  );

  const bars =
    chart === "bars" ? (
      <div
        className="absolute inset-0 flex items-end gap-1.5 sm:gap-2"
        aria-hidden="true"
      >
        {Array.from({ length: slotCount }, (_, index) => (
          <div
            key={`bar-${index}`}
            className="flex h-full min-w-0 flex-1 items-end justify-center gap-[2px]"
          >
            {geometry.series.map((item) => {
              const height = item.bars[index];
              if (height === undefined) return null;
              const tone = SERIES_TONES[item.tone];
              const isActive = safeActive === index;
              const isPeak =
                showPeak &&
                item.id === primary.id &&
                geometry.peakIndex === index;
              return (
                <motion.span
                  key={item.id}
                  className={cn(
                    "w-full max-w-[8px] rounded-t-[3px]",
                    tone.text,
                    tone.bar,
                    item.dashed ? "opacity-40" : isActive ? "opacity-100" : "opacity-90",
                  )}
                  style={{
                    height: `${height * 100}%`,
                    ...(isPeak
                      ? { boxShadow: "0 0 14px -2px currentColor" }
                      : null),
                  }}
                  initial={reduce ? false : { scaleY: 0.4, opacity: 0 }}
                  animate={{ scaleY: 1, opacity: 1 }}
                  transition={{
                    duration: 0.5,
                    delay: reduce ? 0 : index * 0.022,
                    ease: EASE,
                  }}
                />
              );
            })}
          </div>
        ))}
      </div>
    ) : null;

  const lineChart =
    chart !== "bars" ? (
      <svg
        viewBox={`0 0 ${width} ${height}`}
        preserveAspectRatio="none"
        className="absolute inset-0 h-full w-full"
        aria-hidden="true"
      >
        {geometry.series.map((item, seriesIndex) => {
          const tone = SERIES_TONES[item.tone];
          const fillId = `${gradientId}-fill-${seriesIndex}`;
          const lineId = `${gradientId}-line-${seriesIndex}`;
          return (
            <g key={item.id} className={tone.text}>
              <defs>
                <linearGradient id={fillId} x1="0" y1="0" x2="0" y2="1">
                  <stop
                    offset="0%"
                    stopColor="currentColor"
                    stopOpacity="0.38"
                  />
                  <stop
                    offset="55%"
                    stopColor="currentColor"
                    stopOpacity="0.12"
                  />
                  <stop offset="100%" stopColor="currentColor" stopOpacity="0" />
                </linearGradient>
                <linearGradient id={lineId} x1="0" y1="0" x2="1" y2="0">
                  <stop
                    offset="0%"
                    stopColor="currentColor"
                    stopOpacity="0.3"
                  />
                  <stop
                    offset="35%"
                    stopColor="currentColor"
                    stopOpacity="0.9"
                  />
                  <stop
                    offset="100%"
                    stopColor="currentColor"
                    stopOpacity="1"
                  />
                </linearGradient>
              </defs>
              {chart === "area" && item.area && !item.dashed ? (
                <path
                  d={item.areaPath}
                  fill={`url(#${fillId})`}
                  stroke="none"
                />
              ) : null}
              {item.dashed ? (
                <path
                  d={item.line}
                  fill="none"
                  stroke="currentColor"
                  strokeOpacity="0.42"
                  strokeWidth="1.8"
                  strokeDasharray="5 5"
                  strokeLinecap="round"
                />
              ) : (
                <>
                  <path
                    d={item.line}
                    fill="none"
                    stroke={`url(#${lineId})`}
                    strokeOpacity="0.4"
                    strokeWidth="2.4"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                  />
                  <motion.path
                    d={item.line}
                    fill="none"
                    stroke={`url(#${lineId})`}
                    strokeWidth="2.6"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    style={{ filter: "drop-shadow(0 0 6px currentColor)" }}
                    initial={reduce ? false : { pathLength: 0 }}
                    animate={{ pathLength: 1 }}
                    transition={{
                      duration: reduce ? 0 : 1.1,
                      delay: reduce ? 0 : seriesIndex * 0.12,
                      ease: EASE,
                    }}
                  />
                </>
              )}
              {item.coords.map((point) => (
                <circle
                  key={`dot-${item.id}-${point.index}`}
                  cx={point.x}
                  cy={point.y}
                  r={item.dashed ? 1.8 : 2.2}
                  fill="currentColor"
                  fillOpacity={item.dashed ? 0.35 : 0.55}
                />
              ))}
            </g>
          );
        })}
        <g className={SERIES_TONES[primary.tone].text}>
          {showPeak && geometry.peakIndex !== lastIndex ? (
            <g>
              <circle
                cx={geometry.peak.x}
                cy={geometry.peak.y}
                r="5.5"
                fill="currentColor"
                fillOpacity="0.12"
              />
              <circle
                cx={geometry.peak.x}
                cy={geometry.peak.y}
                r="4.5"
                fill="none"
                stroke="currentColor"
                strokeOpacity="0.55"
                strokeWidth="1.5"
              />
            </g>
          ) : null}
          <circle
            cx={geometry.last.x}
            cy={geometry.last.y}
            r="4"
            fill="currentColor"
            style={{ filter: "drop-shadow(0 0 8px currentColor)" }}
          />
          {active ? (
            <g>
              <line
                x1={active.x}
                x2={active.x}
                y1="0"
                y2={height}
                stroke="currentColor"
                strokeOpacity="0.2"
                strokeWidth="1"
                strokeDasharray="3 3"
              />
              <circle
                cx={active.x}
                cy={active.y}
                r="4.5"
                fill="currentColor"
                style={{ filter: "drop-shadow(0 0 6px currentColor)" }}
              />
            </g>
          ) : null}
        </g>
      </svg>
    ) : null;

  return (
    <div className="flex flex-col gap-2">
      <div className="flex gap-2">
        {showAxis ? (
          <div
            className="flex w-10 shrink-0 flex-col justify-between py-1 text-right text-[10px] font-medium tabular-nums text-muted-foreground"
            aria-hidden="true"
          >
            {[...geometry.ticks].reverse().map((tick) => (
              <span key={`tick-${tick.value}`} className="truncate leading-none">
                {formatAxis(tick.value)}
              </span>
            ))}
          </div>
        ) : null}

        <div className="relative min-w-0 flex-1">
          {showAverage && geometry.averageY !== null ? (
            <span
              className="pointer-events-none absolute left-1 z-10 -translate-y-1/2 rounded bg-background/80 px-1.5 py-0.5 text-[10px] font-medium text-muted-foreground backdrop-blur-sm"
              style={{
                top: `${clamp((geometry.averageY / height) * 100, 5, 95)}%`,
              }}
            >
              {averageLabel}
            </span>
          ) : null}

          {geometry.goalY !== null ? (
            <span
              className="pointer-events-none absolute right-1 z-10 -translate-y-1/2 rounded bg-background/80 px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-amber-600 backdrop-blur-sm dark:text-amber-400"
              style={{
                top: `${clamp((geometry.goalY / height) * 100, 5, 95)}%`,
              }}
            >
              {goalLabel}
            </span>
          ) : null}

          <div
            ref={plotRef}
            role="group"
            aria-label={`${title} chart`}
            aria-describedby={showTooltip ? hintId : undefined}
            tabIndex={showTooltip ? 0 : undefined}
            onPointerMove={handlePointerMove}
            onPointerLeave={handlePointerLeave}
            onFocus={
              showTooltip
                ? () => setActiveIndex((current) => current ?? lastIndex)
                : undefined
            }
            onBlur={showTooltip ? () => setActiveIndex(null) : undefined}
            onKeyDown={handleKeyDown}
            className={cn(
              "relative w-full rounded-md outline-none",
              showTooltip &&
                "cursor-crosshair focus-visible:ring-2 focus-visible:ring-ring/50 focus-visible:ring-offset-2 focus-visible:ring-offset-card",
            )}
            style={{ height }}
          >
            {grid}
            {lineChart}
            {bars}
            {references}

            {markerPoints.length > 0 ? (
              <div
                className="pointer-events-none absolute inset-0 z-10"
                aria-hidden="true"
              >
                {markerPoints.map((marker, index) => {
                  const tone = MARKER_TONES[marker.tone ?? "primary"];
                  const shift =
                    marker.ratio <= 0.08
                      ? "0%"
                      : marker.ratio >= 0.92
                        ? "-100%"
                        : "-50%";
                  return (
                    <React.Fragment key={`marker-${marker.label}-${index}`}>
                      <span
                        className={cn(
                          "absolute inset-y-0 border-l border-dashed",
                          tone.line,
                        )}
                        style={{ left: `${marker.ratio * 100}%` }}
                      />
                      <span
                        className={cn(
                          "absolute top-0 rounded px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide backdrop-blur-sm",
                          tone.pill,
                        )}
                        style={{
                          left: `${marker.ratio * 100}%`,
                          transform: `translateX(${shift})`,
                        }}
                      >
                        {marker.label}
                      </span>
                    </React.Fragment>
                  );
                })}
              </div>
            ) : null}

            {markerPoints.length > 0 ? (
              <ul className="sr-only">
                {markerPoints.map((marker, index) => (
                  <li key={`marker-sr-${marker.label}-${index}`}>
                    {marker.label} at{" "}
                    {labels?.[marker.index] ?? `point ${marker.index + 1}`}
                  </li>
                ))}
              </ul>
            ) : null}

            {showTooltip && active ? (
              <>
                <motion.div
                  key={`tooltip-${active.index}`}
                  initial={reduce ? false : { opacity: 0, y: 4, scale: 0.97 }}
                  animate={{ opacity: 1, y: 0, scale: 1 }}
                  transition={{ duration: reduce ? 0 : 0.16, ease: EASE }}
                  className="pointer-events-none absolute z-20 min-w-[8.5rem] rounded-lg border bg-popover px-2.5 py-2 text-popover-foreground shadow-lg"
                  style={{
                    left: `${tooltipX * 100}%`,
                    top: `${tooltipY * 100}%`,
                    transform: `translate(${tooltipTranslateX}, ${tooltipTranslateY})`,
                    transformOrigin:
                      tooltipTranslateX === "-100%"
                        ? "top right"
                        : tooltipTranslateX === "0%"
                          ? "top left"
                          : "top center",
                  }}
                  aria-hidden="true"
                >
                  <span className="block text-[10px] font-medium uppercase tracking-wide text-muted-foreground">
                    {activeLabel}
                  </span>
                  <span className="block text-sm font-semibold tabular-nums">
                    {formatValue(headlineValue ?? active.value)}
                  </span>
                  {geometry.series.length > 1 ? (
                    <span className="mt-1 flex flex-col gap-0.5">
                      {geometry.series.map((item) => {
                        const value =
                          safeActive === null
                            ? undefined
                            : item.points[safeActive];
                        if (value === undefined) return null;
                  const tone = SERIES_TONES[item.tone ?? "primary"];
                        return (
                          <span
                            key={item.id}
                            className="flex items-center justify-between gap-3 text-[11px]"
                          >
                            <span className="flex items-center gap-1.5 text-muted-foreground">
                              <span
                                className={cn("size-1.5 rounded-full", tone.dot)}
                                aria-hidden="true"
                              />
                              {item.label}
                            </span>
                            <span className="tabular-nums">
                              {formatValue(value)}
                            </span>
                          </span>
                        );
                      })}
                    </span>
                  ) : activePrevious !== null ? (
                    <span className="mt-0.5 flex items-center justify-between gap-3 text-[11px] text-muted-foreground">
                      <span>{previousSeries?.label ?? "Previous"}</span>
                      <span className="tabular-nums">
                        {formatValue(activePrevious)}
                      </span>
                    </span>
                  ) : null}
                  {activeDelta !== null ? (
                    <span
                      className={cn(
                        "mt-1 inline-flex items-center gap-0.5 rounded px-1 py-0.5 text-[10px] font-medium tabular-nums",
                        activeDelta >= 0
                          ? "bg-emerald-500/10 text-emerald-600 dark:text-emerald-400"
                          : "bg-rose-500/10 text-rose-600 dark:text-rose-400",
                      )}
                    >
                      {activeDelta >= 0 ? "+" : ""}
                      {activeDelta.toFixed(1)}% vs{" "}
                      {(previousSeries?.label ?? "previous").toLowerCase()}
                    </span>
                  ) : null}
                </motion.div>
                <p className="sr-only" aria-live="polite">
                  {activeLabel}: {formatValue(headlineValue ?? active.value)}.
                  {geometry.series
                    .map((item) => {
                      const value =
                        safeActive === null ? undefined : item.points[safeActive];
                      return value === undefined
                        ? ""
                        : ` ${item.label}: ${formatValue(value)}.`;
                    })
                    .join("")}
                </p>
              </>
            ) : null}
          </div>
        </div>
      </div>

      {showTooltip ? (
        <p id={hintId} className="sr-only">
          Use the arrow keys to inspect each point of the {title} chart. Press
          Home or End to jump to the first or last point.
        </p>
      ) : null}

      {labels && labels.length > 0 ? (
        <div className="flex gap-2">
          {showAxis ? <span className="w-10 shrink-0" aria-hidden="true" /> : null}
          <div
            className="flex flex-1 justify-between gap-1 text-[10px] font-medium text-muted-foreground"
            aria-hidden="true"
          >
            {labels.map((label, index) => (
              <span key={`${label}-${index}`} className="truncate">
                {label}
              </span>
            ))}
          </div>
        </div>
      ) : null}
    </div>
  );
}

/**
 * An analytics panel with a headline metric, a segmented period switcher and a
 * self-drawing area, line or bar chart. Each period can carry several series
 * (for example revenue by channel), each with its own accent, dashed treatment
 * and optional area fill; a previous period is drawn as a dashed comparison.
 * The panel also supports goal and average references, labelled event
 * annotations, multi-series hover and keyboard tooltips, peak insight, axis
 * labels and a row of summary figures. Visitors can switch the chart treatment,
 * and every period animates the counter, cross-fades the plot and re-draws each
 * path. The plot measures its own width so curves, dots and annotations stay
 * undistorted on any breakpoint. The tab list supports arrow keys, Home and
 * End, and ships as a card, glass surface or borderless panel with loading and
 * empty states.
 *
 * @requires react, motion/react, lucide-react
 */
export function StatsChartTabs({
  title,
  description,
  accent = "primary",
  currentLabel = "Current",
  periods,
  defaultPeriod,
  period: controlledPeriod,
  prefix,
  suffix,
  decimals = 0,
  compact = false,
  locale = "en-US",
  goal,
  goalLabel = "Goal",
  chart = "area",
  chartHeight = 180,
  footer,
  valueFormatter,
  axisFormatter,
  onPeriodChange,
  loading = false,
  empty = false,
  emptyLabel = "No data for this period",
  variant = "card",
  showComparison = true,
  comparisonLabel = "Previous",
  showGrid = true,
  showAxis = true,
  showLegend = true,
  showPeak = true,
  showTooltip = true,
  defaultActiveIndex,
  markers: markerList,
  showMarkers = true,
  showAverage = false,
  averageLabel = "Average",
  showInsight = true,
  showChartSwitcher = false,
  onChartChange,
  deltaSuffix = "%",
  invertDelta = false,
  className,
  ...props
}: StatsChartTabsProps) {
  const reduce = useHydratedReducedMotion();
  const reactId = React.useId().replace(/[^a-zA-Z0-9-]/g, "");
  const panelId = `stats-panel-${reactId}`;
  const tabBaseId = `stats-tab-${reactId}`;
  const gradientId = `stats-gradient-${reactId}`;
  const firstPeriod = periods[0];
  const [uncontrolledId, setUncontrolledId] = React.useState(
    defaultPeriod ?? firstPeriod?.id ?? "",
  );
  const [activeChart, setActiveChart] =
    React.useState<StatsChartTabsChart>(chart);
  const activeId = controlledPeriod ?? uncontrolledId;
  const tabRefs = React.useRef<Record<string, HTMLButtonElement | null>>({});
  const current =
    periods.find((period) => period.id === activeId) ?? firstPeriod;

  React.useEffect(() => {
    setActiveChart(chart);
  }, [chart]);

  const formatter = React.useMemo(() => {
    const numberFormat = new Intl.NumberFormat(locale, {
      notation: compact ? "compact" : "standard",
      minimumFractionDigits: decimals,
      maximumFractionDigits: decimals,
    });
    return (value: number) =>
      valueFormatter ? valueFormatter(value) : numberFormat.format(value);
  }, [compact, decimals, locale, valueFormatter]);

  const axis = React.useMemo(() => {
    if (axisFormatter) return axisFormatter;
    const compactFormat = new Intl.NumberFormat(locale, {
      notation: "compact",
      maximumFractionDigits: 1,
    });
    return (value: number) => compactFormat.format(value);
  }, [axisFormatter, locale]);

  const chartSeries = React.useMemo<StatsSeries[]>(() => {
    if (!current) return [];
    const base: StatsSeries[] =
      current.series && current.series.length > 0
        ? current.series.map((item, index) => ({
            ...item,
            id: item.id ?? `series-${index}`,
            tone: item.tone ?? (index === 0 ? accent : "muted"),
            area: item.area ?? index === 0,
          }))
        : [
            {
              id: "__current",
              label: currentLabel,
              points: current.points,
              tone: accent,
              area: true,
            },
          ];
    if (showComparison && current.previous && current.previous.length > 1) {
      base.push({
        id: "__previous",
        label: comparisonLabel,
        points: current.previous,
        tone: "muted",
        dashed: true,
        area: false,
      });
    }
    return base;
  }, [accent, comparisonLabel, current, currentLabel, showComparison]);

  const choose = React.useCallback(
    (period: StatsPeriod) => {
      setUncontrolledId(period.id);
      onPeriodChange?.(period);
    },
    [onPeriodChange],
  );

  const chooseChart = React.useCallback(
    (next: StatsChartTabsChart) => {
      setActiveChart(next);
      onChartChange?.(next);
    },
    [onChartChange],
  );

  const handleKeyDown = (event: React.KeyboardEvent, index: number) => {
    if (periods.length < 2) return;
    let nextIndex = index;
    if (event.key === "ArrowRight") nextIndex = (index + 1) % periods.length;
    else if (event.key === "ArrowLeft")
      nextIndex = (index - 1 + periods.length) % periods.length;
    else if (event.key === "Home") nextIndex = 0;
    else if (event.key === "End") nextIndex = periods.length - 1;
    else return;
    event.preventDefault();
    const next = periods[nextIndex];
    if (!next) return;
    choose(next);
    tabRefs.current[next.id]?.focus();
  };

  const frame =
    variant === "plain"
      ? "text-foreground"
      : variant === "glass"
        ? "rounded-2xl border border-border/60 bg-card/60 p-5 text-card-foreground shadow-sm backdrop-blur sm:p-6"
        : "rounded-2xl border bg-card p-5 text-card-foreground shadow-sm sm:p-6";
  const maxWidth = variant === "plain" ? "max-w-4xl" : "max-w-3xl";

  if (loading) {
    return (
      <div
        data-slot="stats-chart-tabs"
        data-variant={variant}
        data-accent={accent}
        data-state="loading"
        aria-busy="true"
        className={cn(
          "flex w-full flex-col gap-6",
          maxWidth,
          frame,
          className,
        )}
        {...props}
      >
        <div className="flex items-start justify-between gap-4">
          <div className="flex flex-col gap-2">
            <span className="block h-4 w-36 rounded bg-muted motion-safe:animate-pulse" />
            <span className="block h-3 w-52 rounded bg-muted motion-safe:animate-pulse" />
          </div>
          <span className="block h-9 w-44 rounded-lg bg-muted motion-safe:animate-pulse" />
        </div>
        <span className="block h-10 w-48 rounded-lg bg-muted motion-safe:animate-pulse" />
        <span
          className="block w-full rounded-xl bg-muted motion-safe:animate-pulse"
          style={{ height: Math.max(96, chartHeight) }}
        />
        <div className="grid grid-cols-3 gap-4 border-t pt-4">
          {[0, 1, 2].map((item) => (
            <span
              key={item}
              className="block h-8 rounded bg-muted motion-safe:animate-pulse"
            />
          ))}
        </div>
      </div>
    );
  }

  if (empty || !current || current.points.length < 2) {
    return (
      <div
        data-slot="stats-chart-tabs"
        data-variant={variant}
        data-accent={accent}
        data-state="empty"
        className={cn(
          "flex w-full flex-col gap-5",
          maxWidth,
          frame,
          className,
        )}
        {...props}
      >
        <div className="flex flex-col gap-1">
          <h3 className="text-base font-semibold tracking-[-0.01em]">{title}</h3>
          {description ? (
            <p className="text-sm leading-5 text-muted-foreground">
              {description}
            </p>
          ) : null}
        </div>
        <div
          className="flex flex-col items-center justify-center gap-3 rounded-xl border border-dashed bg-muted/20 px-6 text-center"
          style={{ height: Math.max(120, chartHeight) }}
        >
          <svg
            viewBox="0 0 32 32"
            fill="none"
            className="size-8 text-muted-foreground/60"
            aria-hidden="true"
          >
            <path
              d="M4 24.5h24M7 20l5-6 5 3 7-9"
              stroke="currentColor"
              strokeWidth="1.6"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
            <circle cx="24" cy="8" r="2" fill="currentColor" />
          </svg>
          <p className="text-sm font-medium text-muted-foreground">
            {emptyLabel}
          </p>
        </div>
      </div>
    );
  }

  const goalValue = current.goal ?? goal;
  const summary = current.footer ?? footer;
  const markerListValue = current.markers ?? markerList;
  const hasComparison = chartSeries.length > 1;
  const up = current.delta >= 0;
  const flat = current.delta === 0;
  const good = invertDelta ? !up : up;
  const tone = flat ? "neutral" : good ? "positive" : "negative";
  const badgeTone =
    tone === "neutral"
      ? "bg-muted text-muted-foreground"
      : tone === "positive"
        ? "bg-emerald-500/10 text-emerald-600 dark:text-emerald-400"
        : "bg-rose-500/10 text-rose-600 dark:text-rose-400";

  let peakIndex = 0;
  for (let index = 1; index < current.points.length; index++) {
    if (current.points[index]! > current.points[peakIndex]!) peakIndex = index;
  }
  const peakValue = current.points[peakIndex]!;
  const peakLabel = current.labels?.[peakIndex];
  const averageValue =
    current.points.reduce((total, value) => total + value, 0) /
    current.points.length;
  const aboveAverage =
    averageValue === 0
      ? 0
      : ((peakValue - averageValue) / Math.abs(averageValue)) * 100;

  return (
    <div
      data-slot="stats-chart-tabs"
      data-variant={variant}
      data-accent={accent}
      data-chart={activeChart}
      data-state="default"
      className={cn(
        "flex w-full flex-col gap-5",
        maxWidth,
        frame,
        className,
      )}
      {...props}
    >
      <div className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
        <div className="flex min-w-0 flex-col gap-1">
          <h3 className="text-base font-semibold tracking-[-0.01em]">{title}</h3>
          {description ? (
            <p className="text-sm leading-5 text-muted-foreground">
              {description}
            </p>
          ) : null}
        </div>

        <div
          role="tablist"
          aria-label={`${title} period`}
          aria-orientation="horizontal"
          className="relative inline-flex shrink-0 self-start rounded-lg bg-muted p-1"
        >
          {periods.map((period, index) => {
            const selected = period.id === current.id;
            return (
              <button
                key={period.id}
                ref={(node) => {
                  tabRefs.current[period.id] = node;
                }}
                type="button"
                role="tab"
                id={`${tabBaseId}-${period.id}`}
                aria-selected={selected}
                aria-controls={panelId}
                tabIndex={selected ? 0 : -1}
                onClick={() => choose(period)}
                onKeyDown={(event) => handleKeyDown(event, index)}
                className={cn(
                  "relative rounded-md px-3 py-1.5 text-sm font-medium transition-colors outline-none",
                  "focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-1 focus-visible:ring-offset-muted",
                  selected
                    ? "text-foreground"
                    : "text-muted-foreground hover:text-foreground",
                )}
              >
                {selected ? (
                  <motion.span
                    layoutId={`stats-pill-${reactId}`}
                    className="absolute inset-0 rounded-md bg-card shadow-sm ring-1 ring-border/70 dark:bg-[#232b3e] dark:ring-white/15"
                    transition={
                      reduce
                        ? { duration: 0 }
                        : { type: "spring", stiffness: 420, damping: 34 }
                    }
                  />
                ) : null}
                <span
                  className={cn(
                    "relative z-10",
                    selected
                      ? "text-foreground font-semibold"
                      : "text-muted-foreground hover:text-foreground",
                  )}
                >
                  {period.label}
                </span>
              </button>
            );
          })}
        </div>
      </div>

      <div
        id={panelId}
        role="tabpanel"
        aria-labelledby={`${tabBaseId}-${current.id}`}
        className="flex flex-col gap-4"
      >
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div className="flex min-w-0 flex-col gap-2">
            <div className="flex flex-wrap items-baseline gap-x-3 gap-y-2">
              <span className="flex items-baseline gap-0.5 text-4xl font-semibold leading-none tracking-[-0.04em] sm:text-5xl">
                {prefix ? (
                  <span className="text-[0.55em] font-medium text-muted-foreground">
                    {prefix}
                  </span>
                ) : null}
                <AnimatedValue
                  value={current.value}
                  formatter={formatter}
                  reduce={reduce}
                />
                {suffix ? (
                  <span className="text-[0.38em] font-normal text-muted-foreground">
                    {suffix}
                  </span>
                ) : null}
              </span>

              <span
                className={cn(
                  "inline-flex items-center gap-1 rounded-md px-2 py-1 text-sm font-medium tabular-nums",
                  badgeTone,
                )}
              >
                {flat ? null : up ? (
                  <ArrowUpRight className="size-4" aria-hidden="true" />
                ) : (
                  <ArrowDownRight className="size-4" aria-hidden="true" />
                )}
                <span className="sr-only">
                  {flat ? "no change" : up ? "increase" : "decrease"}{" "}
                </span>
                <span aria-hidden="true">
                  {Math.abs(current.delta)}
                  {deltaSuffix}{" "}
                  <span className="font-normal opacity-70">vs previous</span>
                </span>
              </span>
            </div>

            {current.hint ? (
              <motion.p
                key={`${current.id}-hint`}
                initial={reduce ? false : { opacity: 0, y: 4 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ duration: 0.3, ease: EASE }}
                className="text-sm text-muted-foreground"
              >
                {current.hint}
              </motion.p>
            ) : null}

            {showInsight ? (
              <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
                <Sparkles
                  className={cn(
                    "size-3.5 shrink-0",
                    SERIES_TONES[accent].text,
                  )}
                  aria-hidden="true"
                />
                <span>
                  Peak{" "}
                  <span className="font-medium text-foreground tabular-nums">
                    {formatter(peakValue)}
                  </span>
                  {peakLabel ? ` on ${peakLabel}` : ""},{" "}
                  {aboveAverage >= 0 ? "+" : ""}
                  {aboveAverage.toFixed(0)}% versus average.
                </span>
              </p>
            ) : null}
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 text-xs text-muted-foreground">
            {showLegend && hasComparison
              ? chartSeries.map((item) => {
                  const tone = SERIES_TONES[item.tone ?? accent];
                  return (
                    <span
                      key={item.id}
                      className="inline-flex items-center gap-1.5"
                    >
                      {item.dashed ? (
                        <span
                          aria-hidden="true"
                          className={cn(
                            "h-px w-4 border-t border-dashed",
                            tone.text,
                          )}
                          style={{ borderColor: "currentColor" }}
                        />
                      ) : (
                        <span
                          aria-hidden="true"
                          className={cn("size-2 rounded-full", tone.dot)}
                        />
                      )}
                      {item.label}
                    </span>
                  );
                })
              : null}
          </div>

          {showChartSwitcher ? (
            <div
              role="group"
              aria-label={`${title} chart type`}
              className="inline-flex items-center gap-0.5 rounded-lg border bg-muted/40 p-0.5"
            >
              {CHART_TYPES.map((type) => {
                const selected = type === activeChart;
                return (
                  <button
                    key={type}
                    type="button"
                    aria-pressed={selected}
                    aria-label={`${CHART_LABELS[type]} chart`}
                    title={`${CHART_LABELS[type]} chart`}
                    onClick={() => chooseChart(type)}
                    className={cn(
                      "relative inline-flex size-7 items-center justify-center rounded-md transition-colors outline-none",
                      "focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-1 focus-visible:ring-offset-muted",
                      selected
                        ? "bg-card text-foreground shadow-sm ring-1 ring-border/70 dark:bg-[#232b3e] dark:ring-white/15"
                        : "text-muted-foreground hover:text-foreground",
                    )}
                  >
                    <ChartTypeIcon chart={type} className="size-3.5" />
                  </button>
                );
              })}
            </div>
          ) : null}
        </div>

        <div className="relative w-full">
          <AnimatePresence mode="wait" initial={false}>
            <motion.div
              key={`${current.id}-${activeChart}`}
              initial={reduce ? false : { opacity: 0, y: 6 }}
              animate={{ opacity: 1, y: 0 }}
              exit={reduce ? { opacity: 0 } : { opacity: 0, y: -6 }}
              transition={{ duration: reduce ? 0 : 0.28, ease: EASE }}
              className="w-full"
            >
              <Chart
                title={title}
                series={chartSeries}
                points={current.points}
                labels={current.labels}
                goal={goalValue}
                goalLabel={goalLabel}
                averageLabel={averageLabel}
                chart={activeChart}
                height={Math.max(96, chartHeight)}
                reduce={reduce}
                gradientId={gradientId}
                formatValue={formatter}
                formatAxis={axis}
                showGrid={showGrid}
                showAxis={showAxis}
                showAverage={showAverage}
                showPeak={showPeak}
                showTooltip={showTooltip}
                defaultActiveIndex={defaultActiveIndex}
                markers={markerListValue}
                showMarkers={showMarkers}
              />
            </motion.div>
          </AnimatePresence>
        </div>
      </div>

      <p className="sr-only" aria-live="polite">
        {current.label}: {prefix ?? ""}
        {formatter(current.value)}
        {suffix ?? ""}.{" "}
        {flat
          ? "No change versus the previous period."
          : `${up ? "Up" : "Down"} ${Math.abs(current.delta)}${deltaSuffix} versus the previous period.`}{" "}
        {current.points.length > 1
          ? `The plot runs from ${formatter(current.points[0]!)} to ${formatter(
              current.points[current.points.length - 1]!,
            )}.`
          : ""}
        {goalValue !== undefined
          ? ` The goal is ${formatter(goalValue)}.`
          : ""}
      </p>

      {summary && summary.length > 0 ? (
        <dl
          className="grid gap-3 border-t pt-4"
          style={{
            gridTemplateColumns: "repeat(auto-fit, minmax(90px, 1fr))",
          }}
        >
          {summary.map((item) => (
            <div key={item.label} className="flex flex-col gap-1">
              <dt className="truncate text-xs text-muted-foreground">
                {item.label}
              </dt>
              <dd className="text-lg font-semibold tabular-nums tracking-[-0.02em]">
                {item.value}
              </dd>
            </div>
          ))}
        </dl>
      ) : null}
    </div>
  );
}

export default StatsChartTabs;

