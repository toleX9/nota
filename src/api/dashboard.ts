// src/api/dashboard.ts
import { client } from "@/api/client";
import { useEffect, useState } from "react";

export interface DashboardStats {
  documents:  number;
  flashcards: number;
  qa_queries: number;
  streak:     number;
}

export async function getDashboardStats(): Promise<DashboardStats> {
  return client.get<DashboardStats>("/dashboard/stats");
}

/** Simple hook — no extra library needed */
export function useDashboardStats() {
  const [data,      setData]      = useState<DashboardStats | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [error,     setError]     = useState<Error | null>(null);

  async function load() {
    setIsLoading(true);
    try {
      const stats = await getDashboardStats();
      setData(stats);
      setError(null);
    } catch (e) {
      setError(e as Error);
    } finally {
      setIsLoading(false);
    }
  }

  useEffect(() => { load(); }, []);

  return { data, isLoading, error, refetch: load };
}
