import { useEffect, useState } from "react";

/**
 * How many Inbox items need a person now, for the menu's Inbox count. The Inbox page publishes
 * it whenever it loads; the shell reads it (and asks once itself when the Inbox is not open).
 */
let current: number | null = null;
const listeners = new Set<(count: number | null) => void>();

export function publishInboxCount(count: number | null) {
  current = count;
  listeners.forEach((listener) => listener(count));
}

export function inboxCountKnown(): boolean {
  return current !== null;
}

export function useInboxCount(): number | null {
  const [count, setCount] = useState<number | null>(current);
  useEffect(() => {
    listeners.add(setCount);
    setCount(current);
    return () => {
      listeners.delete(setCount);
    };
  }, []);
  return count;
}
