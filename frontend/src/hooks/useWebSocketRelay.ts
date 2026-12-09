import { useEffect } from "react";
import { useTerminalStore } from "../store/useTerminalStore";
import type {
  AiAnalystSuggestion,
  Candle,
  ExecutionConfig,
  FeedHealth,
  Order,
  PendingTradeApproval,
  SessionStatus,
  StrategyStateSnapshot,
  Tick,
  Timeframe,
} from "../types/trading";

function playApprovalChime() {
  try {
    const AudioCtx = window.AudioContext || (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
    if (!AudioCtx) return;
    const ctx = new AudioCtx();
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = "sine";
    osc.frequency.value = 880;
    gain.gain.value = 0.08;
    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.start();
    osc.stop(ctx.currentTime + 0.16);
  } catch {
    // ignore audio permission issues
  }
}

export function useWebSocketRelay(): void {
  const setSession = useTerminalStore((s) => s.setSession);
  const setFeed = useTerminalStore((s) => s.setFeed);
  const upsertTicksBatch = useTerminalStore((s) => s.upsertTicksBatch);
  const upsertOrder = useTerminalStore((s) => s.upsertOrder);
  const setLiveCandlesBatch = useTerminalStore((s) => s.setLiveCandlesBatch);
  const setExecutionConfig = useTerminalStore((s) => s.setExecutionConfig);
  const upsertApproval = useTerminalStore((s) => s.upsertApproval);
  const upsertStrategyState = useTerminalStore((s) => s.upsertStrategyState);
  const upsertAiSuggestion = useTerminalStore((s) => s.upsertAiSuggestion);
  const pushLog = useTerminalStore((s) => s.pushLog);
  const addToast = useTerminalStore((s) => s.addToast);

  useEffect(() => {
    let ws: WebSocket | null = null;
    let reconnectTimer: number | null = null;
    let flushTimer: number | null = null;
    let closed = false;
    const tickBuffer = new Map<number, Tick>();
    const candleBuffer = new Map<string, { instrument_id: number; timeframe: Timeframe; candle: Candle }>();

    // Flush coalesced ticks & candles ~8 times per second to prevent UI thrashing
    flushTimer = window.setInterval(() => {
      if (tickBuffer.size > 0) {
        const batch = Array.from(tickBuffer.values());
        tickBuffer.clear();
        upsertTicksBatch(batch);
      }
      if (candleBuffer.size > 0) {
        const cBatch = Array.from(candleBuffer.values());
        candleBuffer.clear();
        setLiveCandlesBatch(cBatch);
      }
    }, 125);

    const connect = () => {
      if (closed) return;
      const proto = window.location.protocol === "https:" ? "wss" : "ws";
      const url = `${proto}://${window.location.host}/ws`;
      ws = new WebSocket(url);

      ws.onmessage = (evt) => {
        try {
          const msg = JSON.parse(evt.data);
          if (msg.type === "session_status") {
            setSession(msg.data as SessionStatus);
          } else if (msg.type === "heartbeat") {
            if (msg.data?.session) setSession(msg.data.session as SessionStatus);
            if (msg.data?.feed) setFeed(msg.data.feed as FeedHealth);
          } else if (msg.type === "market_batch") {
            const ticksArr = (msg.data?.ticks ?? []) as Tick[];
            const candlesArr = (msg.data?.candles ?? []) as {
              instrument_id: number;
              timeframe: Timeframe;
              candle: Candle;
            }[];
            for (const t of ticksArr) {
              tickBuffer.set(t.instrument_id, t);
            }
            for (const c of candlesArr) {
              candleBuffer.set(`${c.instrument_id}:${c.timeframe}`, c);
            }
          } else if (msg.type === "tick") {
            const t = msg.data as Tick;
            tickBuffer.set(t.instrument_id, t);
          } else if (msg.type === "order_update") {
            upsertOrder(msg.data as Order);
          } else if (msg.type === "candle_update") {
            const cu = msg.data as { instrument_id: number; timeframe: Timeframe; candle: Candle };
            candleBuffer.set(`${cu.instrument_id}:${cu.timeframe}`, cu);
          } else if (msg.type === "price_alert") {
            addToast({
              type: "warning",
              title: `Alert: ${msg.data.symbol} @ ₹${Number(msg.data.ltp ?? 0).toFixed(2)}`,
              message: `${msg.data.condition} ₹${msg.data.target_price} ${msg.data.note ?? ""}`,
            });
          } else if (msg.type === "pending_approval") {
            const apr = msg.data as PendingTradeApproval;
            upsertApproval(apr);
            if (useTerminalStore.getState().executionConfig.sound_enabled) {
              playApprovalChime();
            }
            addToast({
              type: "warning",
              title: `Approve Trade: ${apr.txn_type} ${apr.qty} ${apr.symbol}`,
              message: `@ ₹${apr.entry_price.toFixed(2)} | SL ₹${apr.sl_trigger_price.toFixed(2)} (${apr.remaining_seconds}s)`,
            });
          } else if (msg.type === "approval_updated") {
            upsertApproval(msg.data as PendingTradeApproval);
          } else if (msg.type === "execution_mode") {
            setExecutionConfig(msg.data as ExecutionConfig);
          } else if (msg.type === "strategy_state") {
            upsertStrategyState(msg.data as StrategyStateSnapshot);
          } else if (msg.type === "ai_suggestion") {
            upsertAiSuggestion(msg.data as AiAnalystSuggestion);
          } else if (msg.type === "log_event") {
            pushLog({
              id: `${msg.timestamp}-${Math.random().toString(36).slice(2, 6)}`,
              timestamp: msg.timestamp,
              level: msg.data.level,
              category: msg.data.category,
              message: msg.data.message,
              details: msg.data.details,
            });
          }
        } catch {
          // ignore malformed frames
        }
      };

      ws.onclose = () => {
        if (!closed) {
          reconnectTimer = window.setTimeout(connect, 2500);
        }
      };
    };

    connect();
    return () => {
      closed = true;
      if (reconnectTimer) clearTimeout(reconnectTimer);
      if (flushTimer) clearInterval(flushTimer);
      ws?.close();
    };
  }, [setSession, setFeed, upsertTicksBatch, upsertOrder, setLiveCandlesBatch, pushLog, addToast]);
}
