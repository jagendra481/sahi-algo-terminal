import { useState, type FormEvent } from "react";
import { KeyRound, ShieldCheck, X } from "lucide-react";
import { api, ApiError } from "../api/client";
import { useTerminalStore } from "../store/useTerminalStore";
import type { KeyType } from "../types/trading";

export function LoginModal() {
  const { showLoginModal, setShowLoginModal, refreshAll, addToast } = useTerminalStore();

  const [keyId, setKeyId] = useState("");
  const [secret, setSecret] = useState("");
  const [keyType, setKeyType] = useState<KeyType>("REGULAR");
  const [totpCode, setTotpCode] = useState("");
  const [totpSecret, setTotpSecret] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  if (!showLoginModal) return null;

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setErrorMsg(null);
    setSubmitting(true);
    try {
      await api.login({
        key_id: keyId.trim(),
        secret: secret.trim(),
        key_type: keyType,
        totp_code: keyType === "TOTP" && totpCode.trim() ? totpCode.trim() : undefined,
        totp_secret: keyType === "TOTP" && totpSecret.trim() ? totpSecret.trim() : undefined,
      });
      addToast({
        type: "success",
        title: "Connected to Sahi",
        message: "Access token minted (valid until 06:00 IST).",
      });
      setSecret("");
      setTotpCode("");
      setTotpSecret("");
      setShowLoginModal(false);
      await refreshAll();
    } catch (err) {
      const msg =
        err instanceof ApiError
          ? `${err.code}: ${err.message}${err.hint ? ` — ${err.hint}` : ""}`
          : "Authentication failed";
      setErrorMsg(msg);
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4">
      <div className="w-full max-w-md rounded-lg border border-slate-200 bg-white p-5 shadow-2xl dark:border-[#1E222D] dark:bg-[#131722]">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2">
            <KeyRound className="h-4 w-4 text-blue-500" />
            <h2 className="text-sm font-bold">Connect Sahi Broker API</h2>
          </div>
          <button
            onClick={() => setShowLoginModal(false)}
            className="rounded p-1 text-slate-400 hover:bg-slate-100 dark:hover:bg-[#1E222D]"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <p className="mt-2 text-xs text-slate-500 dark:text-slate-400">
          Credentials stay on your backend only and are never stored in browser storage. Tokens expire daily at 06:00 IST.
        </p>

        <form onSubmit={handleSubmit} className="mt-4 space-y-3 text-xs">
          <div>
            <label className="mb-1 block font-medium text-slate-500 dark:text-slate-400">
              API Key Type
            </label>
            <div className="grid grid-cols-2 gap-2">
              {(["REGULAR", "TOTP"] as const).map((kt) => (
                <button
                  type="button"
                  key={kt}
                  onClick={() => setKeyType(kt)}
                  className={`rounded border px-3 py-1.5 font-semibold transition ${
                    keyType === kt
                      ? "border-blue-500 bg-blue-500/15 text-blue-400"
                      : "border-slate-200 text-slate-500 dark:border-[#1E222D] dark:text-slate-400"
                  }`}
                >
                  {kt === "REGULAR" ? "Regular (Dashboard Approved)" : "TOTP (Self-Approving)"}
                </button>
              ))}
            </div>
          </div>

          <div>
            <label className="mb-1 block font-medium text-slate-500 dark:text-slate-400">
              API Key ID (pk_...)
            </label>
            <input
              type="text"
              required
              value={keyId}
              onChange={(e) => setKeyId(e.target.value)}
              placeholder="pk_..."
              className="w-full rounded border border-slate-300 bg-slate-50 px-3 py-2 font-mono text-xs outline-none focus:border-blue-500 dark:border-[#1E222D] dark:bg-[#0B0E14]"
            />
          </div>

          <div>
            <label className="mb-1 block font-medium text-slate-500 dark:text-slate-400">
              API Secret (sahi_sk_...)
            </label>
            <input
              type="password"
              required
              value={secret}
              onChange={(e) => setSecret(e.target.value)}
              placeholder="sahi_sk_..."
              className="w-full rounded border border-slate-300 bg-slate-50 px-3 py-2 font-mono text-xs outline-none focus:border-blue-500 dark:border-[#1E222D] dark:bg-[#0B0E14]"
            />
          </div>

          {keyType === "TOTP" && (
            <div className="grid grid-cols-2 gap-2">
              <div>
                <label className="mb-1 block font-medium text-slate-500 dark:text-slate-400">
                  6-Digit TOTP Code
                </label>
                <input
                  type="text"
                  maxLength={6}
                  value={totpCode}
                  onChange={(e) => setTotpCode(e.target.value)}
                  placeholder="042917"
                  className="w-full rounded border border-slate-300 bg-slate-50 px-3 py-2 font-mono text-xs outline-none focus:border-blue-500 dark:border-[#1E222D] dark:bg-[#0B0E14]"
                />
              </div>
              <div>
                <label className="mb-1 block font-medium text-slate-500 dark:text-slate-400">
                  Or TOTP Secret (Auto)
                </label>
                <input
                  type="password"
                  value={totpSecret}
                  onChange={(e) => setTotpSecret(e.target.value)}
                  placeholder="Optional Base32"
                  className="w-full rounded border border-slate-300 bg-slate-50 px-3 py-2 font-mono text-xs outline-none focus:border-blue-500 dark:border-[#1E222D] dark:bg-[#0B0E14]"
                />
              </div>
            </div>
          )}

          {keyType === "REGULAR" && (
            <div className="flex items-start gap-2 rounded border border-amber-500/30 bg-amber-500/10 p-2.5 text-[11px] text-amber-400">
              <ShieldCheck className="h-4 w-4 shrink-0 mt-0.5" />
              <span>Regular keys must be approved daily in your Sahi API Dashboard before minting a token.</span>
            </div>
          )}

          {errorMsg && (
            <div className="rounded border border-red-500/40 bg-red-500/15 p-2.5 text-xs text-red-400">
              {errorMsg}
            </div>
          )}

          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={() => setShowLoginModal(false)}
              className="rounded border border-slate-300 px-3 py-1.5 font-medium dark:border-[#1E222D]"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={submitting}
              className="rounded bg-blue-600 px-4 py-1.5 font-semibold text-white hover:bg-blue-500 disabled:opacity-50"
            >
              {submitting ? "Minting Token..." : "Sign In"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
