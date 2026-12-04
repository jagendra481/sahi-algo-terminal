export function isFnoSegment(segment: string): boolean {
  const s = segment.toUpperCase();
  return s === "NFO" || s === "BFO";
}

export function lotsToQuantity(lots: number, lotSize: number): number {
  const cleanLots = Math.max(1, Math.floor(Number(lots) || 0));
  const cleanLotSize = Math.max(1, Math.floor(Number(lotSize) || 1));
  return cleanLots * cleanLotSize;
}

export function validateOrderQuantity(
  qty: number,
  lotSize: number,
  isFno: boolean
): { valid: boolean; error: string | null } {
  if (!Number.isFinite(qty) || !Number.isInteger(qty) || qty < 1) {
    return { valid: false, error: "Quantity must be a positive whole number." };
  }
  const cleanLot = Math.max(1, Math.floor(Number(lotSize) || 1));
  if ((isFno || cleanLot > 1) && cleanLot > 1 && qty % cleanLot !== 0) {
    return { valid: false, error: `Quantity must be a multiple of ${cleanLot}` };
  }
  return { valid: true, error: null };
}
