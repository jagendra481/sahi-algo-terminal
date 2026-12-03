import { FolderPlus, Plus, Trash2 } from "lucide-react";
import type { RuleNode, RuleOperand } from "../types/trading";

const INDICATORS = [
  "ema",
  "sma",
  "wma",
  "rsi",
  "macd",
  "bollinger",
  "atr",
  "supertrend",
  "vwap",
  "adx",
  "stochastic",
  "cci",
  "obv",
  "donchian",
  "keltner",
  "pivot",
  "avg_volume",
];

const OPERATORS: { value: NonNullable<RuleNode["operator"]>; label: string }[] = [
  { value: ">", label: ">" },
  { value: "<", label: "<" },
  { value: ">=", label: ">=" },
  { value: "<=", label: "<=" },
  { value: "==", label: "==" },
  { value: "crosses_above", label: "Crosses Above" },
  { value: "crosses_below", label: "Crosses Below" },
  { value: "within_n_bars", label: "Within N Bars" },
];

export function defaultCondition(): RuleNode {
  return {
    type: "condition",
    left: { kind: "indicator", name: "ema", params: { period: 9 }, multiplier: 1 },
    operator: "crosses_above",
    right: { kind: "indicator", name: "ema", params: { period: 21 }, multiplier: 1 },
  };
}

function OperandEditor({
  operand,
  onChange,
}: {
  operand: RuleOperand;
  onChange: (next: RuleOperand) => void;
}) {
  return (
    <div className="flex flex-wrap items-center gap-1 rounded border border-slate-200 bg-slate-50 p-1.5 dark:border-[#1E222D] dark:bg-[#0B0E14]">
      <select
        value={operand.kind}
        onChange={(e) => {
          const k = e.target.value as RuleOperand["kind"];
          if (k === "indicator") {
            onChange({ kind: "indicator", name: "ema", params: { period: 14 }, multiplier: 1 });
          } else if (k === "ohlcv") {
            onChange({ kind: "ohlcv", field: "close", multiplier: 1 });
          } else if (k === "pattern") {
            onChange({ kind: "pattern", name: "bullish_engulfing" });
          } else {
            onChange({ kind: "constant", value: 50 });
          }
        }}
        className="rounded border border-slate-300 bg-white px-1.5 py-0.5 text-[11px] dark:border-[#1E222D] dark:bg-[#131722]"
      >
        <option value="indicator">Indicator</option>
        <option value="ohlcv">OHLCV</option>
        <option value="constant">Constant</option>
        <option value="pattern">Candle Pattern</option>
      </select>

      {operand.kind === "indicator" && (
        <>
          <select
            value={operand.name ?? "ema"}
            onChange={(e) => onChange({ ...operand, name: e.target.value })}
            className="rounded border border-slate-300 bg-white px-1.5 py-0.5 text-[11px] font-semibold dark:border-[#1E222D] dark:bg-[#131722]"
          >
            {INDICATORS.map((ind) => (
              <option key={ind} value={ind}>
                {ind.toUpperCase()}
              </option>
            ))}
          </select>
          {operand.name !== "vwap" && operand.name !== "obv" && operand.name !== "pivot" && (
            <input
              type="number"
              min={1}
              value={Number(operand.params?.period ?? 14)}
              onChange={(e) =>
                onChange({
                  ...operand,
                  params: { ...(operand.params ?? {}), period: Number(e.target.value) },
                })
              }
              title="Period"
              className="w-14 rounded border border-slate-300 bg-white px-1.5 py-0.5 font-mono text-[11px] dark:border-[#1E222D] dark:bg-[#131722]"
            />
          )}
          <input
            type="number"
            step="0.1"
            value={operand.multiplier ?? 1}
            onChange={(e) => onChange({ ...operand, multiplier: Number(e.target.value) })}
            title="Multiplier (e.g. 1.5x)"
            className="w-12 rounded border border-slate-300 bg-white px-1 py-0.5 font-mono text-[11px] dark:border-[#1E222D] dark:bg-[#131722]"
          />
          <span className="text-[10px] text-slate-400">×</span>
        </>
      )}

      {operand.kind === "ohlcv" && (
        <select
          value={operand.field ?? "close"}
          onChange={(e) => onChange({ ...operand, field: e.target.value })}
          className="rounded border border-slate-300 bg-white px-1.5 py-0.5 text-[11px] dark:border-[#1E222D] dark:bg-[#131722]"
        >
          {["open", "high", "low", "close", "volume"].map((f) => (
            <option key={f} value={f}>
              {f.toUpperCase()}
            </option>
          ))}
        </select>
      )}

      {operand.kind === "constant" && (
        <input
          type="number"
          step="any"
          value={operand.value ?? 0}
          onChange={(e) => onChange({ ...operand, value: Number(e.target.value) })}
          className="w-20 rounded border border-slate-300 bg-white px-1.5 py-0.5 font-mono text-[11px] dark:border-[#1E222D] dark:bg-[#131722]"
        />
      )}

      {operand.kind === "pattern" && (
        <select
          value={operand.name ?? "bullish_engulfing"}
          onChange={(e) => onChange({ ...operand, name: e.target.value })}
          className="rounded border border-slate-300 bg-white px-1.5 py-0.5 text-[11px] dark:border-[#1E222D] dark:bg-[#131722]"
        >
          {[
            "doji",
            "hammer",
            "shooting_star",
            "bullish_engulfing",
            "bearish_engulfing",
            "bullish_harami",
            "bearish_harami",
            "morning_star",
            "evening_star",
            "inside_bar",
          ].map((p) => (
            <option key={p} value={p}>
              {p}
            </option>
          ))}
        </select>
      )}
    </div>
  );
}

export function VisualRuleBuilder({
  node,
  onChange,
  onDelete,
  depth = 0,
}: {
  node: RuleNode;
  onChange: (next: RuleNode) => void;
  onDelete?: () => void;
  depth?: number;
}) {
  if (node.type === "group") {
    const children = node.children ?? [];
    return (
      <div
        className={`space-y-2 rounded-md border p-2.5 ${
          depth % 2 === 0
            ? "border-blue-500/30 bg-blue-500/5"
            : "border-purple-500/30 bg-purple-500/5"
        }`}
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-1.5">
            {(["AND", "OR", "NOT"] as const).map((logic) => (
              <button
                key={logic}
                type="button"
                onClick={() => onChange({ ...node, logic })}
                className={`rounded px-2 py-0.5 text-[10px] font-bold ${
                  (node.logic ?? "AND") === logic
                    ? "bg-blue-600 text-white"
                    : "border border-slate-300 text-slate-400 dark:border-[#1E222D]"
                }`}
              >
                {logic}
              </button>
            ))}
          </div>

          <div className="flex items-center gap-1">
            <button
              type="button"
              onClick={() => onChange({ ...node, children: [...children, defaultCondition()] })}
              className="flex items-center gap-1 rounded border border-emerald-500/40 bg-emerald-500/10 px-2 py-0.5 text-[10px] font-semibold text-emerald-400"
            >
              <Plus className="h-3 w-3" /> Condition
            </button>
            <button
              type="button"
              onClick={() =>
                onChange({
                  ...node,
                  children: [
                    ...children,
                    { type: "group", logic: "OR", children: [defaultCondition()] },
                  ],
                })
              }
              className="flex items-center gap-1 rounded border border-blue-500/40 bg-blue-500/10 px-2 py-0.5 text-[10px] font-semibold text-blue-400"
            >
              <FolderPlus className="h-3 w-3" /> Group
            </button>
            {onDelete && (
              <button
                type="button"
                onClick={onDelete}
                className="rounded p-1 text-red-400 hover:bg-red-500/15"
              >
                <Trash2 className="h-3 w-3" />
              </button>
            )}
          </div>
        </div>

        <div className="space-y-2 pl-2">
          {children.map((ch, idx) => (
            <VisualRuleBuilder
              key={idx}
              node={ch}
              depth={depth + 1}
              onChange={(updated) => {
                const next = [...children];
                next[idx] = updated;
                onChange({ ...node, children: next });
              }}
              onDelete={() => {
                onChange({ ...node, children: children.filter((_, i) => i !== idx) });
              }}
            />
          ))}
        </div>
      </div>
    );
  }

  return (
    <div className="flex flex-wrap items-center gap-2 rounded border border-slate-200 bg-white p-2 dark:border-[#1E222D] dark:bg-[#131722]">
      <OperandEditor
        operand={node.left ?? { kind: "indicator", name: "ema", params: { period: 9 } }}
        onChange={(left) => onChange({ ...node, left })}
      />

      <select
        value={node.operator ?? ">"}
        onChange={(e) =>
          onChange({ ...node, operator: e.target.value as RuleNode["operator"] })
        }
        className="rounded border border-blue-500/40 bg-blue-500/10 px-2 py-1 text-[11px] font-bold text-blue-400"
      >
        {OPERATORS.map((o) => (
          <option key={o.value} value={o.value}>
            {o.label}
          </option>
        ))}
      </select>

      {node.operator === "within_n_bars" && (
        <input
          type="number"
          min={1}
          max={50}
          value={node.within_bars ?? 3}
          onChange={(e) => onChange({ ...node, within_bars: Number(e.target.value) })}
          title="Within N bars"
          className="w-12 rounded border border-slate-300 bg-slate-50 px-1.5 py-1 font-mono text-[11px] dark:border-[#1E222D] dark:bg-[#0B0E14]"
        />
      )}

      <OperandEditor
        operand={node.right ?? { kind: "constant", value: 0 }}
        onChange={(right) => onChange({ ...node, right })}
      />

      {onDelete && (
        <button
          type="button"
          onClick={onDelete}
          className="ml-auto rounded p-1 text-slate-400 hover:bg-red-500/15 hover:text-red-400"
        >
          <Trash2 className="h-3.5 w-3.5" />
        </button>
      )}
    </div>
  );
}
