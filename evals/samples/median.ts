/** Statistics for the price chart. */

export function median(prices: number[]): number {
  if (prices.length === 0) {
    throw new RangeError("median needs at least one price");
  }
  const sorted = [...prices].sort();
  const middle = Math.floor(sorted.length / 2);
  return sorted.length % 2 === 1 ? sorted[middle] : (sorted[middle - 1] + sorted[middle]) / 2;
}
