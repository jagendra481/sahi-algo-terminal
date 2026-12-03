import { useEffect } from "react";
import { useTerminalStore } from "../store/useTerminalStore";
import type { Candle, FeedHealth, Order, SessionStatus, Tick, Timeframe } from "../types/trading";

export function useWebSocketRelay(): void {
  const setSession = useTerminalStore((s) => s.setSession);
  const setFeed = useTerminalStore((s) => s.setFeed);
  const upsertTick = useTerminalStore((s) => s.upsertTick);
  const upsertOrder = useTerminalStore((s) => s.upsertOrder);
  const setLiveCandle = useTerminalStore((s) => s.setLiveCandle);
  const pushLog = useTerminalStore((s) => s.pushLog);

  useEffect(() => {
    let ws: WebSocket | null = null;
    let reconnectTimer: number | null = null;
    let closed = false;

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
          } else if (msg.type === "tick") {
            upsertTick(msg.data as Tick);
          } else if (msg.type === "order_update") {
            upsertOrder(msg.data as Order);
          } else if (msg.type === "candle_update") {
            setLiveCandle(
              msg.data as { instrument_id: number; timeframe: Timeframe; candle: Candle }
            );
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
      ws?.close();
    };
  }, [setSession, setFeed, upsertTick, upsertOrder, setLiveCandle, pushLog]);
}
