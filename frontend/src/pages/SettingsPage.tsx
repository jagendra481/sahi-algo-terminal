import { useEffect, useState } from "react";
import { Bell, Download, Globe, Plus, RefreshCw, Save } from "lucide-react";
import { api, ApiError } from "../api/client";
import type { AiTestConnectionResult } from "../types/trading";
import { LogConsole } from "../components/LogConsole";
import { useTerminalStore } from "../store/useTerminalStore";

export function SettingsPage() {
  const { session, setShowLoginModal, addToast, refreshAll, summary } = useTerminalStore();

  const [tgToken, setTgToken] = useState("");
  const [tgChat, setTgChat] = useState("");
  const [smtpHost, setSmtpHost] = useState("");
  const [smtpPort, setSmtpPort] = useState(587);
  const [smtpUser, setSmtpUser] = useState("");
  const [smtpPass, setSmtpPass] = useState("");
  const [smtpTo, setSmtpTo] = useState("");
  const [egressIp, setEgressIp] = useState<string | null>(null);
  const [paperCapital, setPaperCapital] = useState(1000000);
  const [resettingPaper, setResettingPaper] = useState(false);
  const [aiCfg, setAiCfg] = useState<{
    provider?: "auto" | "gemini" | "anthropic";
    active_provider?: "gemini" | "anthropic";
    api_key_configured: boolean;
    gemini_api_key_configured?: boolean;
    anthropic_api_key_configured?: boolean;
    model: string;
    available_models: string[];
    min_risk_reward: number;
    max_calls_per_minute: number;
    daily_call_limit: number;
    daily_cost_limit_usd: number;
    daily_calls_used: number;
    daily_cost_usd: number;
    second_opinion_mode: "show_only" | "block_strong_disagree";
    disagree_confidence_threshold: number;
    auto_on_candle_close: boolean;
    auto_on_strategy_signal: boolean;
  } | null>(null);
  const [savingAi, setSavingAi] = useState(false);
  const [testingAi, setTestingAi] = useState(false);
  const [aiTestResult, setAiTestResult] = useState<AiTestConnectionResult | null>(null);

  const handleResetPaper = async () => {
    setResettingPaper(true);
    try {
      const res = await api.resetPaperAccount(paperCapital);
      addToast({
        type: "success",
        title: "Paper Balance Reset",
        message: `Virtual capital set to ₹${res.initial_capital.toLocaleString("en-IN")} (PAPER).`,
      });
      await refreshAll();
    } catch (err) {
      addToast({
        type: "error",
        title: "Paper Reset Failed",
        message: err instanceof ApiError ? err.message : "Failed to reset paper account",
      });
    } finally {
      setResettingPaper(false);
    }
  };

  useEffect(() => {
    api
      .getSettings()
      .then((res) => {
        const a = res.alerts;
        setTgChat(String(a.telegram_chat_id ?? ""));
        setSmtpHost(String(a.smtp_host ?? ""));
        setSmtpPort(Number(a.smtp_port ?? 587));
        setSmtpUser(String(a.smtp_user ?? ""));
        setSmtpTo(String(a.smtp_to_email ?? ""));
      })
      .catch(() => {});
    api.getAiConfig().then(setAiCfg).catch(() => {});
  }, []);

  const handleSaveAi = async () => {
    if (!aiCfg) return;
    setSavingAi(true);
    try {
      const updated = await api.updateAiConfig(aiCfg);
      setAiCfg(updated);
      addToast({ type: "success", title: "AI Analyst Settings Saved" });
    } catch (err) {
      addToast({
        type: "error",
        title: "AI Settings Error",
        message: err instanceof ApiError ? err.message : "Failed to save AI settings",
      });
    } finally {
      setSavingAi(false);
    }
  };

  const handleTestAiConnection = async () => {
    if (!aiCfg) return;
    setTestingAi(true);
    try {
      const res = await api.testAiConnection({
        provider: aiCfg.provider ?? "auto",
        model: aiCfg.model,
      });
      setAiTestResult(res);
      addToast({
        type: res.ok ? "success" : "error",
        title: res.ok ? `AI Connected (${res.model})` : `AI Test Failed (${res.category})`,
        message: res.ok ? `Reply: "${res.reply_preview}" (${res.latency_ms}ms)` : res.message,
      });
    } catch (err) {
      addToast({
        type: "error",
        title: "AI Test Error",
        message: err instanceof ApiError ? err.message : "Failed to test AI connection",
      });
    } finally {
      setTestingAi(false);
    }
  };

  const handleSaveAlerts = async () => {
    try {
      await api.updateSettings({
        alerts: {
          telegram_bot_token: tgToken || undefined,
          telegram_chat_id: tgChat,
          smtp_host: smtpHost,
          smtp_port: smtpPort,
          smtp_user: smtpUser,
          smtp_password: smtpPass || undefined,
          smtp_to_email: smtpTo,
        },
      });
      setTgToken("");
      setSmtpPass("");
      addToast({ type: "success", title: "Notification Settings Saved" });
    } catch (err) {
      const msg = err instanceof ApiError ? err.message : "Save failed";
      addToast({ type: "error", title: "Settings Error", message: msg });
    }
  };

  const handleTestAlert = async () => {
    const res = await api.testAlert();
    addToast({
      type: "info",
      title: "Test Alert Dispatched",
      message: `Telegram: ${res.dispatched.telegram} | Email: ${res.dispatched.email}`,
    });
  };

  const handleDetectIp = async () => {
    const res = await fetch("/api/settings/egress-ip").then((r) => r.json());
    setEgressIp(res.ip ?? "Unavailable");
  };

  const handleReconcile = async () => {
    const res = await fetch("/api/portfolio/reconcile", { method: "POST" }).then((r) => r.json());
    addToast({
      type: "info",
      title: res.ran ? "Reconciliation Complete" : "Reconciliation Skipped",
      message: res.ran ? `Mismatches: ${res.discrepancies.length}` : res.reason,
    });
  };

  return (
    <div className="space-y-3 text-xs">
      <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
        <div className="rounded-md border border-slate-200 bg-white p-4 dark:border-[#1E222D] dark:bg-[#131722]">
          <h3 className="font-bold uppercase tracking-wider text-slate-400">
            Sahi Broker Session, Static IP & Reconciliation
          </h3>
          <div className="mt-3 space-y-2">
            <div>Key ID: <span className="font-mono">{session?.key_id ?? "Not connected"}</span></div>
            <div>Key Type: <span className="font-mono">{session?.key_type ?? "REGULAR"}</span></div>
            <div>Scopes: <span className="font-mono text-slate-400">{session?.scopes?.join(", ") || "—"}</span></div>
            <div>
              Static IP Status:{" "}
              {session?.static_ip_error ? (
                <span className="text-red-400">{session.static_ip_error}</span>
              ) : (
                <span className="text-emerald-400">No IP rejection recorded</span>
              )}
            </div>
            {egressIp && (
              <div>
                Detected Egress IP: <span className="font-mono font-bold text-blue-400">{egressIp}</span>
              </div>
            )}
            <div className="flex flex-wrap gap-2 pt-2">
              <button
                onClick={() => setShowLoginModal(true)}
                className="rounded bg-blue-600 px-3 py-1.5 font-semibold text-white"
              >
                Update / Re-login
              </button>
              <button
                onClick={handleDetectIp}
                className="flex items-center gap-1 rounded border border-slate-300 px-3 py-1.5 hover:bg-slate-50 dark:border-[#1E222D] dark:hover:bg-[#1E222D]"
              >
                <Globe className="h-3.5 w-3.5" /> Check Egress IP
              </button>
              <button
                onClick={handleReconcile}
                className="flex items-center gap-1 rounded border border-slate-300 px-3 py-1.5 hover:bg-slate-50 dark:border-[#1E222D] dark:hover:bg-[#1E222D]"
              >
                <RefreshCw className="h-3.5 w-3.5" /> Reconcile Positions
              </button>
            </div>
          </div>
        </div>

        <div className="rounded-md border border-slate-200 bg-white p-4 dark:border-[#1E222D] dark:bg-[#131722]">
          <div className="flex items-center justify-between">
            <h3 className="font-bold uppercase tracking-wider text-slate-600 dark:text-slate-400">
              Notification Channels (Telegram & Email)
            </h3>
            <div className="flex gap-1.5">
              <button
                onClick={handleTestAlert}
                className="flex items-center gap-1 rounded border border-slate-300 px-2.5 py-1 hover:bg-slate-50 dark:border-[#1E222D] dark:hover:bg-[#1E222D]"
              >
                <Bell className="h-3 w-3" /> Test
              </button>
              <button
                onClick={handleSaveAlerts}
                className="flex items-center gap-1 rounded bg-emerald-600 px-2.5 py-1 font-semibold text-white"
              >
                <Save className="h-3 w-3" /> Save
              </button>
            </div>
          </div>
          <div className="mt-3 grid grid-cols-2 gap-2">
            <input
              type="password"
              placeholder="Telegram Bot Token"
              value={tgToken}
              onChange={(e) => setTgToken(e.target.value)}
              className="rounded border border-slate-300 bg-slate-50 px-2 py-1.5 text-slate-900 placeholder:text-slate-400 dark:border-[#1E222D] dark:bg-[#0B0E14] dark:text-slate-100"
            />
            <input
              type="text"
              placeholder="Telegram Chat ID"
              value={tgChat}
              onChange={(e) => setTgChat(e.target.value)}
              className="rounded border border-slate-300 bg-slate-50 px-2 py-1.5 text-slate-900 placeholder:text-slate-400 dark:border-[#1E222D] dark:bg-[#0B0E14] dark:text-slate-100"
            />
            <input
              type="text"
              placeholder="SMTP Host (smtp.gmail.com)"
              value={smtpHost}
              onChange={(e) => setSmtpHost(e.target.value)}
              className="rounded border border-slate-300 bg-slate-50 px-2 py-1.5 text-slate-900 placeholder:text-slate-400 dark:border-[#1E222D] dark:bg-[#0B0E14] dark:text-slate-100"
            />
            <input
              type="number"
              placeholder="SMTP Port"
              value={smtpPort}
              onChange={(e) => setSmtpPort(Number(e.target.value))}
              className="rounded border border-slate-300 bg-slate-50 px-2 py-1.5 text-slate-900 placeholder:text-slate-400 dark:border-[#1E222D] dark:bg-[#0B0E14] dark:text-slate-100"
            />
            <input
              type="text"
              placeholder="SMTP User"
              value={smtpUser}
              onChange={(e) => setSmtpUser(e.target.value)}
              className="rounded border border-slate-300 bg-slate-50 px-2 py-1.5 text-slate-900 placeholder:text-slate-400 dark:border-[#1E222D] dark:bg-[#0B0E14] dark:text-slate-100"
            />
            <input
              type="password"
              placeholder="SMTP Password"
              value={smtpPass}
              onChange={(e) => setSmtpPass(e.target.value)}
              className="rounded border border-slate-300 bg-slate-50 px-2 py-1.5 text-slate-900 placeholder:text-slate-400 dark:border-[#1E222D] dark:bg-[#0B0E14] dark:text-slate-100"
            />
            <input
              type="email"
              placeholder="Recipient Email"
              value={smtpTo}
              onChange={(e) => setSmtpTo(e.target.value)}
              className="col-span-2 rounded border border-slate-300 bg-slate-50 px-2 py-1.5 text-slate-900 placeholder:text-slate-400 dark:border-[#1E222D] dark:bg-[#0B0E14] dark:text-slate-100"
            />
          </div>
        </div>
      </div>

      {/* Paper Trading Virtual Balance Card */}
      <div className="rounded-md border border-slate-200 bg-white p-4 dark:border-[#1E222D] dark:bg-[#131722]">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h3 className="flex items-center gap-2 font-bold uppercase tracking-wider text-slate-600 dark:text-slate-400">
              Paper Trading Virtual Account
              <span className="rounded bg-blue-500/15 px-1.5 py-0.5 text-[10px] font-bold text-blue-500">
                PAPER
              </span>
            </h3>
            <p className="mt-1 text-[11px] text-slate-500">
              Current available virtual balance: <strong className="font-mono text-slate-900 dark:text-slate-100">₹{summary.available_funds.toLocaleString("en-IN")}</strong>. Reset clears simulated paper positions/orders and restores starting capital.
            </p>
          </div>
          <div className="flex items-center gap-2">
            <input
              type="number"
              min={1000}
              step={10000}
              value={paperCapital}
              onChange={(e) => setPaperCapital(Math.max(1000, Number(e.target.value) || 1000000))}
              className="w-36 rounded border border-slate-300 bg-slate-50 px-2.5 py-1.5 font-mono text-slate-900 dark:border-[#1E222D] dark:bg-[#0B0E14] dark:text-slate-100"
            />
            <button
              type="button"
              onClick={handleResetPaper}
              disabled={resettingPaper}
              className="flex items-center gap-1 rounded bg-blue-600 px-3 py-1.5 font-semibold text-white hover:bg-blue-500 disabled:opacity-50"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${resettingPaper ? "animate-spin" : ""}`} />
              Reset Paper Balance
            </button>
          </div>
        </div>
      </div>

      {/* AI Analyst (Claude Backend) Configuration */}
      {aiCfg && (
        <div className="rounded-md border border-purple-500/30 bg-white p-4 dark:bg-[#131722]">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="font-bold uppercase tracking-wider text-purple-400">
                AI Analyst (Gemini &amp; Anthropic Claude · Suggestions Only)
              </h3>
              <p className="text-[11px] text-slate-500">
                Active: <strong>{(aiCfg.active_provider ?? "gemini").toUpperCase()}</strong> ·{" "}
                <code>GEMINI_API_KEY</code>:{" "}
                <strong className={aiCfg.gemini_api_key_configured ? "text-emerald-500" : "text-amber-500"}>
                  {aiCfg.gemini_api_key_configured ? "Configured" : "Not Set"}
                </strong>{" "}
                · <code>ANTHROPIC_API_KEY</code>:{" "}
                <strong className={aiCfg.anthropic_api_key_configured ? "text-emerald-500" : "text-amber-500"}>
                  {aiCfg.anthropic_api_key_configured ? "Configured" : "Not Set"}
                </strong>{" "}
                · Today: {aiCfg.daily_calls_used}/{aiCfg.daily_call_limit} calls ($
                {aiCfg.daily_cost_usd.toFixed(4)} / ${aiCfg.daily_cost_limit_usd.toFixed(2)})
              </p>
            </div>
            <div className="flex items-center gap-2">
              <button
                type="button"
                disabled={testingAi}
                onClick={handleTestAiConnection}
                className="flex items-center gap-1 rounded border border-purple-500/40 px-3 py-1.5 font-semibold text-purple-400 hover:bg-purple-500/10 disabled:opacity-50"
              >
                <RefreshCw className={`h-3.5 w-3.5 ${testingAi ? "animate-spin" : ""}`} />
                {testingAi ? "Testing..." : "Test Connection"}
              </button>
              <button
                type="button"
                disabled={savingAi}
                onClick={handleSaveAi}
                className="flex items-center gap-1 rounded bg-purple-600 px-3 py-1.5 font-semibold text-white hover:bg-purple-500 disabled:opacity-50"
              >
                <Save className="h-3.5 w-3.5" />
                {savingAi ? "Saving..." : "Save AI Config"}
              </button>
            </div>
          </div>

          <div className="mt-3 grid grid-cols-2 gap-2 md:grid-cols-5">
            <div>
              <label className="block text-[10px] text-slate-500">AI Provider</label>
              <select
                value={aiCfg.provider ?? "auto"}
                onChange={(e) =>
                  setAiCfg({ ...aiCfg, provider: e.target.value as "auto" | "gemini" | "anthropic" })
                }
                className="w-full rounded border border-slate-300 bg-slate-50 px-2 py-1 dark:border-[#1E222D] dark:bg-[#0B0E14]"
              >
                <option value="auto">Auto (Prefer Gemini)</option>
                <option value="gemini">Google Gemini</option>
                <option value="anthropic">Anthropic Claude</option>
              </select>
            </div>
            <div>
              <label className="block text-[10px] text-slate-500">Model ID</label>
              <input
                type="text"
                list="ai-models-list"
                value={aiCfg.model}
                onChange={(e) => setAiCfg({ ...aiCfg, model: e.target.value })}
                className="w-full rounded border border-slate-300 bg-slate-50 px-2 py-1 font-mono dark:border-[#1E222D] dark:bg-[#0B0E14]"
              />
              <datalist id="ai-models-list">
                {aiCfg.available_models.map((m) => (
                  <option key={m} value={m} />
                ))}
              </datalist>
            </div>
            <div>
              <label className="block text-[10px] text-slate-500">Min Risk:Reward</label>
              <input
                type="number"
                step="0.1"
                value={aiCfg.min_risk_reward}
                onChange={(e) => setAiCfg({ ...aiCfg, min_risk_reward: Number(e.target.value) })}
                className="w-full rounded border border-slate-300 bg-slate-50 px-2 py-1 font-mono dark:border-[#1E222D] dark:bg-[#0B0E14]"
              />
            </div>
            <div>
              <label className="block text-[10px] text-slate-500">Daily Cost Limit ($)</label>
              <input
                type="number"
                step="0.25"
                value={aiCfg.daily_cost_limit_usd}
                onChange={(e) => setAiCfg({ ...aiCfg, daily_cost_limit_usd: Number(e.target.value) })}
                className="w-full rounded border border-slate-300 bg-slate-50 px-2 py-1 font-mono dark:border-[#1E222D] dark:bg-[#0B0E14]"
              />
            </div>
            <div>
              <label className="block text-[10px] text-slate-500">Signal Second Opinion</label>
              <select
                value={aiCfg.second_opinion_mode}
                onChange={(e) =>
                  setAiCfg({
                    ...aiCfg,
                    second_opinion_mode: e.target.value as "show_only" | "block_strong_disagree",
                  })
                }
                className="w-full rounded border border-slate-300 bg-slate-50 px-2 py-1 dark:border-[#1E222D] dark:bg-[#0B0E14]"
              >
                <option value="show_only">Show badge &amp; reason only</option>
                <option value="block_strong_disagree">Block on strong DISAGREE</option>
              </select>
            </div>
          </div>

          <div className="mt-2.5 flex flex-wrap gap-4 text-[11px]">
            <label className="flex items-center gap-1.5">
              <input
                type="checkbox"
                checked={aiCfg.auto_on_candle_close}
                onChange={(e) => setAiCfg({ ...aiCfg, auto_on_candle_close: e.target.checked })}
              />
              Auto analyze on timeframe candle close
            </label>
            <label className="flex items-center gap-1.5">
              <input
                type="checkbox"
                checked={aiCfg.auto_on_strategy_signal}
                onChange={(e) => setAiCfg({ ...aiCfg, auto_on_strategy_signal: e.target.checked })}
              />
              Attach AI second opinion on strategy signals
            </label>
          </div>

          {aiTestResult && (
            <div
              className={`mt-3 space-y-1.5 rounded border p-2.5 text-[11px] ${
                aiTestResult.ok
                  ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-300"
                  : "border-red-500/40 bg-red-500/10 text-red-300"
              }`}
            >
              <div className="flex flex-wrap items-center justify-between gap-2 font-bold">
                <span>
                  {aiTestResult.ok ? "SUCCESS" : aiTestResult.category} · HTTP {aiTestResult.http_status ?? "—"} ·{" "}
                  {aiTestResult.provider.toUpperCase()} ({aiTestResult.model})
                </span>
                <span className="font-mono text-[10px]">{aiTestResult.latency_ms}ms</span>
              </div>
              <div>{aiTestResult.message}</div>
              {aiTestResult.reply_preview && (
                <div className="font-mono text-[10px]">Reply: {aiTestResult.reply_preview}</div>
              )}
              {aiTestResult.error && (
                <details open={!aiTestResult.ok} className="pt-1">
                  <summary className="cursor-pointer font-semibold text-[10px]">
                    Provider Error Details (code={String(aiTestResult.error.code ?? "—")}, status={aiTestResult.error.status || "—"})
                  </summary>
                  <pre className="mt-1 max-h-48 overflow-auto rounded bg-black/30 p-2 font-mono text-[10px] whitespace-pre-wrap">
                    {JSON.stringify(aiTestResult.error, null, 2)}
                  </pre>
                </details>
              )}
              {aiTestResult.sanitized_request && (
                <details className="pt-0.5">
                  <summary className="cursor-pointer font-semibold text-[10px]">
                    Sanitized Request (API key masked)
                  </summary>
                  <pre className="mt-1 max-h-40 overflow-auto rounded bg-black/30 p-2 font-mono text-[10px] whitespace-pre-wrap">
                    {JSON.stringify(aiTestResult.sanitized_request, null, 2)}
                  </pre>
                </details>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

export function LogsAndReportsPage() {
  const [pnlReport, setPnlReport] = useState<{
    daily: { period: string; pnl: number }[];
    equity_curve: { date: string; day_pnl: number; cumulative_pnl: number }[];
  } | null>(null);
  const [journal, setJournal] = useState<
    { id: number; symbol: string; trade_date: string; pnl: number; tags: string; notes: string }[]
  >([]);
  const [jSym, setJSym] = useState("RELIANCE");
  const [jDate, setJDate] = useState(new Date().toISOString().slice(0, 10));
  const [jPnl, setJPnl] = useState(0);
  const [jTags, setJTags] = useState("breakout");
  const [jNotes, setJNotes] = useState("");

  const load = async () => {
    try {
      const [p, j] = await Promise.all([api.getPnlReport(), api.getJournal()]);
      setPnlReport(p);
      setJournal(j.entries);
    } catch {
      // ignore
    }
  };

  useEffect(() => {
    load();
  }, []);

  const handleAddJournal = async () => {
    await api.addJournal({ symbol: jSym, trade_date: jDate, pnl: jPnl, tags: jTags, notes: jNotes });
    setJNotes("");
    await load();
  };

  return (
    <div className="space-y-3 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-slate-200 bg-white p-3 dark:border-[#1E222D] dark:bg-[#131722]">
        <span className="font-bold uppercase tracking-wider text-slate-700 dark:text-slate-300">
          Reports & Audit Exports
        </span>
        <div className="flex flex-wrap gap-2">
          {(["csv", "xlsx", "pdf"] as const).map((fmt) => (
            <a
              key={fmt}
              href={`/api/reports/export?format=${fmt}`}
              className="flex items-center gap-1 rounded border border-slate-300 bg-slate-50 px-2.5 py-1 text-slate-700 hover:border-blue-500 dark:border-[#1E222D] dark:bg-[#0B0E14] dark:text-slate-200"
            >
              <Download className="h-3 w-3" /> Orders {fmt.toUpperCase()}
            </a>
          ))}
          <a
            href="/api/reports/audit-csv"
            className="flex items-center gap-1 rounded border border-slate-300 bg-slate-50 px-2.5 py-1 text-slate-700 hover:border-blue-500 dark:border-[#1E222D] dark:bg-[#0B0E14] dark:text-slate-200"
          >
            <Download className="h-3 w-3" /> Audit CSV
          </a>
        </div>
      </div>

      <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
        <div className="rounded-md border border-slate-200 bg-white p-3 dark:border-[#1E222D] dark:bg-[#131722]">
          <h4 className="mb-2 font-bold uppercase text-slate-600 dark:text-slate-400">
            Day-wise P&L ({pnlReport?.daily.length ?? 0} days)
          </h4>
          <div className="max-h-48 overflow-y-auto divide-y divide-slate-200 font-mono dark:divide-[#1E222D]">
            {(pnlReport?.daily ?? []).length === 0 ? (
              <div className="py-6 text-center text-slate-500">No closed trades yet.</div>
            ) : (
              pnlReport!.daily.map((d) => (
                <div key={d.period} className="flex justify-between py-1.5">
                  <span>{d.period}</span>
                  <span className={d.pnl >= 0 ? "text-emerald-600 dark:text-emerald-400" : "text-red-600 dark:text-red-400"}>
                    ₹{d.pnl.toFixed(2)}
                  </span>
                </div>
              ))
            )}
          </div>
        </div>

        <div className="space-y-2 rounded-md border border-slate-200 bg-white p-3 dark:border-[#1E222D] dark:bg-[#131722]">
          <h4 className="font-bold uppercase text-slate-600 dark:text-slate-400">Trade Journal</h4>
          <div className="grid grid-cols-4 gap-1.5">
            <input
              value={jSym}
              onChange={(e) => setJSym(e.target.value)}
              placeholder="Symbol"
              className="rounded border border-slate-300 bg-slate-50 px-2 py-1 text-slate-900 placeholder:text-slate-400 dark:border-[#1E222D] dark:bg-[#0B0E14] dark:text-slate-100"
            />
            <input
              type="date"
              value={jDate}
              onChange={(e) => setJDate(e.target.value)}
              className="rounded border border-slate-300 bg-slate-50 px-2 py-1 text-slate-900 dark:border-[#1E222D] dark:bg-[#0B0E14] dark:text-slate-100"
            />
            <input
              type="number"
              value={jPnl}
              onChange={(e) => setJPnl(Number(e.target.value))}
              placeholder="P&L ₹"
              className="rounded border border-slate-300 bg-slate-50 px-2 py-1 font-mono text-slate-900 placeholder:text-slate-400 dark:border-[#1E222D] dark:bg-[#0B0E14] dark:text-slate-100"
            />
            <input
              value={jTags}
              onChange={(e) => setJTags(e.target.value)}
              placeholder="Tags"
              className="rounded border border-slate-300 bg-slate-50 px-2 py-1 text-slate-900 placeholder:text-slate-400 dark:border-[#1E222D] dark:bg-[#0B0E14] dark:text-slate-100"
            />
          </div>
          <div className="flex gap-2">
            <input
              value={jNotes}
              onChange={(e) => setJNotes(e.target.value)}
              placeholder="Setup notes, execution mistakes, lessons..."
              className="flex-1 rounded border border-slate-300 bg-slate-50 px-2 py-1 text-slate-900 placeholder:text-slate-400 dark:border-[#1E222D] dark:bg-[#0B0E14] dark:text-slate-100"
            />
            <button
              onClick={handleAddJournal}
              className="flex items-center gap-1 rounded bg-blue-600 px-3 py-1 font-semibold text-white"
            >
              <Plus className="h-3 w-3" /> Add
            </button>
          </div>
          <div className="max-h-32 overflow-y-auto divide-y divide-slate-200 dark:divide-[#1E222D]">
            {journal.map((e) => (
              <div key={e.id} className="py-1.5">
                <div className="flex justify-between font-semibold">
                  <span>{e.symbol} · {e.trade_date} ({e.tags})</span>
                  <span className={e.pnl >= 0 ? "text-emerald-400" : "text-red-400"}>₹{e.pnl}</span>
                </div>
                <div className="text-[11px] text-slate-400">{e.notes}</div>
              </div>
            ))}
          </div>
        </div>
      </div>

      <LogConsole />
    </div>
  );
}
